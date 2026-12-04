import os
import subprocess
import sys
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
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
    run = RunDir.create(tmp_path, ["fanout", "collect"])
    for task in range(4):
        assert _run("work.py", "--run-dir", run.path, "--task", task, "--shots", 32).returncode == 0
    assert _run("collect.py", "--run-dir", run.path, "--num-tasks", 4).returncode == 0
    stages = run.manifest()["stages"]
    assert stages["fanout"]["status"] == "done" and stages["fanout"]["tasks"]["done"] == 4
    assert stages["collect"]["status"] == "done"
    result = read_json(run.result_path)
    assert result["tasks"] == 4 and result["shots"] == 128 and result["ghz_weight"] == 1.0


def test_collect_fails_when_a_task_is_missing(tmp_path):
    run = RunDir.create(tmp_path, ["fanout", "collect"])
    assert _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8).returncode == 0
    assert _run("collect.py", "--run-dir", run.path, "--num-tasks", 2).returncode != 0
    stages = run.manifest()["stages"]
    assert stages["fanout"]["status"] == "failed" and stages["fanout"]["not_done"] == ["1"]
    assert stages["collect"]["status"] == "failed"
    assert not run.result_path.exists()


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
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PYTHONPATH": str(SRC)}
    subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(tmp_path / "runs"), "6", "--shots", "8"],
        check=True, capture_output=True, text=True, env=env,
    )
    first, second = log.read_text().splitlines()
    assert "--array=0-5%4" in first and first.endswith("work.sbatch --shots 8")
    assert "--dependency=afterany:201" in second
    assert "--kill-on-invalid-dep" not in second
    assert second.endswith("collect.sbatch")


def test_collect_runs_after_failed_task_and_records_failure(tmp_path):
    """With afterany, collect runs even though a task failed, and records it."""
    run = RunDir.create(tmp_path, ["fanout", "collect"])
    assert _run("work.py", "--run-dir", run.path, "--task", 0, "--shots", 8).returncode == 0
    # 0 qubits makes the task fail
    assert _run("work.py", "--run-dir", run.path, "--task", 1, "--num-qubits", 0).returncode != 0
    assert _run("collect.py", "--run-dir", run.path, "--num-tasks", 2).returncode != 0
    stages = run.manifest()["stages"]
    assert stages["fanout"]["status"] == "failed" and stages["fanout"]["not_done"] == ["1"]
    assert stages["fanout"]["tasks"]["failed"] == 1
    assert run.tasks("fanout")["1"]["status"] == "failed"
    assert not run.result_path.exists()


@needs_posix
def test_submit_sh_cancels_array_when_collect_submit_fails(tmp_path, fake_slurm):
    env = {**fake_slurm(201, fail_on=2), "PYTHONPATH": str(SRC)}
    proc = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(tmp_path / "runs"), "4"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert proc.returncode != 0
    assert fake_slurm.log.read_text().splitlines()[-1] == "scancel 201"
    assert "collect job:" not in proc.stdout


def test_work_rejects_bad_task_ids(tmp_path):
    run = RunDir.create(tmp_path, ["fanout", "collect"])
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
