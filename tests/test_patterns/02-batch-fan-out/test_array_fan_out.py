import os
import subprocess
import sys
from math import ceil, pi
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

SRC = Path(__file__).resolve().parents[3] / "src"
PATTERN = SRC.parent / "patterns" / "02-batch-fan-out"

needs_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs submit.sh with bash and a fake sbatch; on Windows use WSL2",
)



def _run(script, *args):
    return subprocess.run([sys.executable, str(PATTERN / script), *map(str, args)], check=False)


def test_local_fan_out_then_collect(tmp_path):
    root = tmp_path / "runs"
    _run("run_local.py", "--root", root, "--shots", 512, "--chunk-size", 5).check_returncode()
    run_dirs = list(root.iterdir())
    assert len(run_dirs) == 1
    run = RunDir(run_dirs[0])

    stages = run.manifest()["stages"]
    assert stages["chunk"]["status"] == "done"
    assert stages["chunk"]["tasks"]["done"] == 4
    assert stages["collect"]["status"] == "done"

    result = read_json(run.result_path)
    grid = read_json(run.path / "grid.json")
    rows, columns = grid["shape"]
    assert len(result["grid"]) == rows
    assert all(len(row) == columns for row in result["grid"])
    angles = [[point["gamma"], point["beta"]] for row in result["grid"] for point in row]
    assert angles == grid["points"]
    best = result["best_point"]
    assert (best["gamma"], best["beta"]) == pytest.approx((pi / 2, pi / 8))

    task_provenance = read_json(run.provenance_path)["chunk"]["tasks"]
    assert set(task_provenance) == {"0", "1", "2", "3"}
    for task_id, record in task_provenance.items():
        assert record["status"] == "done"
        assert record["shots"] == 512
        assert record["backend"] == "aer_simulator_from(fake_manila)"
        assert record == read_json(
            run.task_path("chunk", task_id).with_suffix(".provenance.json")
        )


def test_collect_rejects_too_few_points_for_grid_shape(tmp_path, capfd):
    run = RunDir.create(tmp_path, ["chunk", "collect"])
    pairs = [[gamma, beta] for gamma in range(4) for beta in range(4)]
    atomic_write_json(run.path / "grid.json", {"shape": [4, 4], "chunk_size": 16, "points": pairs})
    points = [{"gamma": gamma, "beta": beta, "objective": -0.5} for gamma, beta in pairs[:-1]]
    with run.stage("chunk", task=0):
        atomic_write_json(run.path / "out" / "0.json", {"points": points})

    collect = _run("collect.py", "--run-dir", run.path, "--num-tasks", 1)

    assert collect.returncode != 0
    assert "Expected 16 sweep points for a 4 x 4 grid, got 15" in capfd.readouterr().err
    assert run.manifest()["stages"]["collect"]["status"] == "failed"
    assert not run.result_path.exists()


def test_collect_fails_when_a_task_is_missing(tmp_path):
    run = RunDir.create(tmp_path, ["chunk", "collect"])
    atomic_write_json(
        run.path / "grid.json",
        {"chunk_size": 1, "points": [[0.0, 0.0], [0.0, 0.25]]},
    )

    _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8).check_returncode()
    collect = _run("collect.py", "--run-dir", run.path, "--num-tasks", 2)

    chunk = run.manifest()["stages"]["chunk"]
    assert collect.returncode != 0
    assert chunk["not_done"] == ["1"]
    assert chunk["tasks"]["missing"] == 1


@needs_posix
def test_submit_sh_submits_array_then_dependent_collect(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    (bin_dir / "sbatch").write_text(
        f'#!/bin/bash\necho "sbatch $*" >> {log}\n'
        f'echo $((200 + $(grep -c ^sbatch {log})))\n'
    )
    (bin_dir / "sbatch").chmod(0o755)
    root = tmp_path / "runs"
    chunk_size = 6
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PYTHONPATH": str(SRC)}
    subprocess.run(
        ["bash", str(PATTERN / "submit.sh"), str(root), str(chunk_size), "--shots", "8"],
        check=True, capture_output=True, text=True, env=env,
    )
    run_dirs = list(root.iterdir())
    assert len(run_dirs) == 1
    grid = read_json(run_dirs[0] / "grid.json")
    assert grid["chunk_size"] == chunk_size
    points = grid["points"]
    rows, columns = grid["shape"]
    assert rows * columns == len(points)
    num_tasks = ceil(len(points) / chunk_size)

    first, second = log.read_text().splitlines()
    assert f"--array=0-{num_tasks - 1}%4" in first
    assert first.endswith("work.sbatch --shots 8")
    assert "--dependency=afterany:201" in second
    assert "--kill-on-invalid-dep" not in second
    assert second.endswith("collect.sbatch")


def test_collect_runs_after_failed_task_and_records_failure(tmp_path):
    run = RunDir.create(tmp_path, ["chunk", "collect"])
    atomic_write_json(run.path / "grid.json", {"chunk_size": 1, "points": [[0.0, 0.0]]})

    _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8).check_returncode()
    # Task 1 has no grid points, so the worker records it as failed.
    failed = _run("work.py", "--run-dir", run.path, "--task", 1, "--shots", 8)
    collect = _run("collect.py", "--run-dir", run.path, "--num-tasks", 2)

    chunk = run.manifest()["stages"]["chunk"]
    assert failed.returncode != 0
    assert collect.returncode != 0
    assert chunk["not_done"] == ["1"]
    assert chunk["tasks"]["failed"] == 1

    task_provenance = read_json(run.provenance_path)["chunk"]["tasks"]
    assert set(task_provenance) == {"0"}
    assert task_provenance["0"]["status"] == "done"
    assert task_provenance["0"] == read_json(
        run.task_path("chunk", 0).with_suffix(".provenance.json")
    )

    failed_provenance = read_json(run.task_path("chunk", 1).with_suffix(".provenance.json"))
    assert failed_provenance["status"] == "failed"
    assert failed_provenance["error_message"] == "ValueError"


def test_retry_failure_replaces_task_provenance_and_clears_merged_map(tmp_path):
    run = RunDir.create(tmp_path, ["chunk", "collect"])
    atomic_write_json(
        run.path / "grid.json",
        {"shape": [1, 1], "chunk_size": 1, "points": [[0.0, 0.0]]},
    )

    _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8).check_returncode()
    _run("collect.py", "--run-dir", run.path, "--num-tasks", 1).check_returncode()

    provenance_path = run.task_path("chunk", 0).with_suffix(".provenance.json")
    first_record = read_json(provenance_path)
    assert first_record["status"] == "done"
    assert read_json(run.provenance_path)["chunk"]["tasks"] == {"0": first_record}

    # Retry task 0 with no grid points so it fails with ValueError.
    atomic_write_json(
        run.path / "grid.json",
        {"shape": [1, 1], "chunk_size": 1, "points": []},
    )
    retry = _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8)
    collect = _run("collect.py", "--run-dir", run.path, "--num-tasks", 1)

    assert retry.returncode != 0
    assert collect.returncode != 0

    failed_record = read_json(provenance_path)
    assert failed_record["status"] == "failed"
    assert failed_record["error_message"] == "ValueError"
    assert "shots" not in failed_record
    assert "backend" not in failed_record
    assert read_json(run.provenance_path)["chunk"]["tasks"] == {}


@needs_posix
def test_submit_sh_cancels_array_when_collect_submit_fails(tmp_path, fake_slurm):
    chunk_size = 4
    env = {**fake_slurm(201, fail_on=2), "PYTHONPATH": str(SRC)}
    proc = subprocess.run(
        ["bash", str(PATTERN / "submit.sh"), str(tmp_path / "runs"), str(chunk_size)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert proc.returncode != 0
    assert fake_slurm.log.read_text().splitlines()[-1] == "scancel 201"
    assert "collect job:" not in proc.stdout


def test_work_rejects_bad_task_ids(tmp_path):
    run = RunDir.create(tmp_path, ["chunk", "collect"])
    for bad in ("-1", "../x", "", "abc", "1.5"):
        assert _run("work.py", "--run-dir", run.path, f"--task={bad}").returncode == 2
    assert not (run.path / "tasks").exists() and not (run.path / "out").exists()
    assert not (tmp_path / "x.json").exists()


def test_sbatch_files_set_partition_and_time():
    for name in ("work", "collect"):
        text = (PATTERN / f"{name}.sbatch").read_text()
        assert "#SBATCH --partition=normal" in text
        assert "#SBATCH --time=" in text


@needs_posix
@pytest.mark.parametrize("root", ["runs", "runs with spaces"])
def test_submit_sh_relative_root_is_relative_to_caller(tmp_path, root):
    """Resolve a relative run root from the caller's directory."""
    sbatch = tmp_path / "sbatch"
    sbatch.write_text(
        "#!/bin/bash\n"
        'printf "%s\\0" "$RUN_DIR" "$@" >> "$SBATCH_ARGS_LOG"\n'
        "echo 201\n"
    )
    sbatch.chmod(0o755)
    log = tmp_path / "sbatch-args.log"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "PYTHONPATH": str(SRC),
        "SBATCH_ARGS_LOG": str(log),
    }
    caller = tmp_path / "caller"
    caller.mkdir()
    out = subprocess.run(
        ["bash", str(PATTERN / "submit.sh"), root, "2"],
        cwd=caller, capture_output=True, text=True, env=env, check=True,
    ).stdout
    (run_path,) = (caller / root).iterdir()
    assert f"run dir: {run_path.resolve()}" in out
    assert not (PATTERN / root).exists()
    args = log.read_text().split("\0")
    assert args.count(str(run_path)) == 2
    assert f"--output={run_path}/logs/%A_%a-work.out" in args
    assert f"--output={run_path}/logs/%j-collect.out" in args
