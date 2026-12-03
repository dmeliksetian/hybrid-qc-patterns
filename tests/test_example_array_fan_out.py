import os
import subprocess
import sys
from math import ceil
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

SRC = Path(__file__).resolve().parents[1] / "src"
EXAMPLE = SRC.parent / "examples" / "array_fan_out"

needs_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs submit.sh with bash and a fake sbatch; on Windows use WSL2",
)



def _run(script, *args):
    return subprocess.run([sys.executable, str(EXAMPLE / script), *map(str, args)], check=False)


def test_local_fan_out_then_collect(tmp_path):
    root = tmp_path / "runs"
    _run("run_local.py", "--root", root, "--shots", 32, "--chunk-size", 5).check_returncode()
    run_dirs = list(root.iterdir())
    assert len(run_dirs) == 1
    run = RunDir(run_dirs[0])
    stages = run.manifest()["stages"]
    assert stages["chunk"]["status"] == "done"
    assert stages["chunk"]["tasks"]["done"] == 4
    assert stages["collect"]["status"] == "done"
    result = read_json(run.result_path)
    points = [point for row in result["grid"] for point in row]
    assert result["best_point"] == min(points, key=lambda point: point["objective"])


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
        ["bash", str(EXAMPLE / "submit.sh"), str(root), str(chunk_size), "--shots", "8"],
        check=True, capture_output=True, text=True, env=env,
    )
    run_dirs = list(root.iterdir())
    assert len(run_dirs) == 1
    grid = read_json(run_dirs[0] / "grid.json")
    assert grid["chunk_size"] == chunk_size
    points = grid["points"]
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
    _run("work.py", "--run-dir", run.path, "--task", 1, "--shots", 8)
    collect = _run("collect.py", "--run-dir", run.path, "--num-tasks", 2)

    chunk = run.manifest()["stages"]["chunk"]
    assert collect.returncode != 0
    assert chunk["not_done"] == ["1"]
    assert chunk["tasks"]["failed"] == 1


@needs_posix
def test_submit_sh_cancels_array_when_collect_submit_fails(tmp_path, fake_slurm):
    chunk_size = 4
    env = {**fake_slurm(201, fail_on=2), "PYTHONPATH": str(SRC)}
    proc = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(tmp_path / "runs"), str(chunk_size)],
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
        text = (EXAMPLE / f"{name}.sbatch").read_text()
        assert "#SBATCH --partition=normal" in text
        assert "#SBATCH --time=" in text


@needs_posix
def test_submit_sh_relative_root_is_relative_to_caller(tmp_path, fake_slurm):
    """submit.sh changes into the example directory; a relative ROOT must not follow it."""
    env = {**fake_slurm(201), "PYTHONPATH": str(SRC)}
    caller = tmp_path / "caller"
    caller.mkdir()
    out = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), "runs", "2"],
        cwd=caller, capture_output=True, text=True, env=env, check=True,
    ).stdout
    (run_path,) = (caller / "runs").iterdir()
    assert f"run dir: {run_path.resolve()}" in out
    assert not (EXAMPLE / "runs").exists()
