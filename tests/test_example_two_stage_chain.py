import os
import subprocess
import sys
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

SRC = Path(__file__).resolve().parents[1] / "src"
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "two_stage_chain"

needs_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs submit.sh with bash and a fake sbatch; on Windows use WSL2",
)



def test_local_run_produces_result(tmp_path):
    subprocess.run(
        [sys.executable, str(EXAMPLE / "run_local.py"), "--root", str(tmp_path)], check=True
    )
    (run_path,) = tmp_path.iterdir()
    run = RunDir(run_path)
    statuses = {s: e["status"] for s, e in run.manifest()["stages"].items()}
    assert statuses == {"sample": "done", "postprocess": "done"}
    result = read_json(run.result_path)
    assert result["ghz_weight"] == 1.0
    assert result["parity_expectation"] == 1.0
    assert set(read_json(run.provenance_path)) == {"sample", "postprocess"}


def test_sample_refuses_overwrite(tmp_path):
    run = RunDir.create(tmp_path, ["sample", "postprocess"])
    cmd = [sys.executable, str(EXAMPLE / "sample.py"), "--run-dir", str(run.path)]
    subprocess.run(cmd, check=True)
    assert subprocess.run(cmd, check=False).returncode != 0
    assert subprocess.run([*cmd, "--force"], check=False).returncode == 0


@needs_posix
def test_submit_sh_chains_with_dependency(tmp_path):
    """Run submit.sh against a fake sbatch/scancel and check the real command lines."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    (bin_dir / "sbatch").write_text(
        f'#!/bin/bash\necho "sbatch $*" >> {log}\n'
        f'echo $((100 + $(grep -c ^sbatch {log})))\n'
    )
    (bin_dir / "sbatch").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PYTHONPATH": str(SRC)}
    out = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(tmp_path / "runs"), "--shots", "8"],
        check=True, capture_output=True, text=True, env=env,
    ).stdout
    (run_path,) = (tmp_path / "runs").iterdir()
    run = RunDir(run_path)
    assert run.logs_dir.is_dir()
    first, second = log.read_text().splitlines()
    assert first.endswith("sample.sbatch --shots 8")
    assert "--export" not in first
    assert f"--output={run.logs_dir}/%j-sample.out" in first
    assert "--dependency" not in first
    assert "--dependency=afterok:101 --kill-on-invalid-dep=yes" in second
    assert second.endswith("postprocess.sbatch")
    assert "sample job: 101" in out and "postprocess job: 102" in out


def test_sbatch_files_have_headers():
    # Only checks that the expected strings are present, not that the scripts run; the real
    # check is the integration test on the testbed.
    for stage in ("sample", "postprocess"):
        text = (EXAMPLE / f"{stage}.sbatch").read_text()
        assert f"#SBATCH --job-name=tsc-{stage}" in text
        assert "set -euo pipefail" in text
        assert f"python -u {stage}.py" in text
        assert "#SBATCH --partition=normal" in text
        assert "#SBATCH --time=" in text


@needs_posix
def test_submit_sh_cancels_sample_when_second_submit_fails(tmp_path, fake_slurm):
    env = {**fake_slurm(101, fail_on=2), "PYTHONPATH": str(SRC)}
    proc = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(tmp_path / "runs")],
        capture_output=True, text=True, env=env, check=False,
    )
    assert proc.returncode != 0
    first, second, cancel = fake_slurm.log.read_text().splitlines()
    assert first.startswith("sbatch") and second.startswith("sbatch")
    assert cancel == "scancel 101"  # the already-submitted sample job is not left running
    assert "postprocess job:" not in proc.stdout


@needs_posix
def test_submit_sh_relative_root_is_relative_to_caller(tmp_path, fake_slurm):
    """submit.sh changes into the example directory; a relative ROOT must not follow it."""
    env = {**fake_slurm(101), "PYTHONPATH": str(SRC)}
    caller = tmp_path / "caller"
    caller.mkdir()
    out = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), "runs"],
        cwd=caller, capture_output=True, text=True, env=env, check=True,
    ).stdout
    (run_path,) = (caller / "runs").iterdir()
    assert f"run dir: {run_path.resolve()}" in out
    assert not (EXAMPLE / "runs").exists()
