"""
Unit and integration tests for Pattern 1 SQD fan-out (`--fanout`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

PATTERN_DIR = Path(__file__).resolve().parents[3] / "patterns" / "01-sample-then-postprocess"
sys.path.insert(0, str(PATTERN_DIR))

from run_local import STAGES, run_local  # noqa: E402
from sqd_fanout import (  # noqa: E402
    DEFAULT_SQD_SEED,
    fanout_stage_names,
    prepare_iteration,
    reduce_iteration,
    run_batch_task,
    write_sqd_config,
)


def test_fanout_matches_single_job_parity(tmp_path: Path) -> None:
    """
    Fan-out matches single-job energy and subspace_dim for identical inputs.
    """
    single_run = RunDir.create(tmp_path / "single", STAGES, run_id="r1")
    run_local(single_run, sample_args=["--shots", "128", "--seed", "7"], fanout=False)

    fanout_stages = ["sample", *fanout_stage_names(2)]
    fanout_run = RunDir.create(tmp_path / "fanout", fanout_stages, run_id="r1")
    run_local(
        fanout_run,
        sample_args=["--shots", "128", "--seed", "7"],
        fanout=True,
        num_iterations=2,
        num_batches=2,
        sqd_seed=DEFAULT_SQD_SEED,
    )

    single_res = read_json(single_run.result_path)
    fanout_res = read_json(fanout_run.result_path)

    assert fanout_res["energy"] == pytest.approx(single_res["energy"])
    assert fanout_res["subspace_dim"] == single_res["subspace_dim"]


def test_reduce_fails_on_missing_batch_without_partial_result(tmp_path: Path) -> None:
    """
    A missing batch output fails reduce cleanly without writing result.json.
    """
    run = RunDir.create(tmp_path / "runs", STAGES, run_id="missing")
    run_local(run, sample_args=["--shots", "128", "--seed", "7"], fanout=False)
    run.result_path.unlink()

    write_sqd_config(run, num_iterations=1, num_batches=2, sqd_seed=DEFAULT_SQD_SEED)
    with run.stage("iter-1-prepare"):
        prepare_iteration(run, 1)
    run_batch_task(run, 1, 0)

    with pytest.raises((FileNotFoundError, RuntimeError)):
        reduce_iteration(run, 1)

    assert not run.result_path.exists()
    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    assert manifest["stages"]["iter-1-batch"]["status"] == "failed"
    assert manifest["stages"]["iter-1-reduce"]["status"] == "failed"


def test_fanout_writes_per_task_provenance_and_marks_stages_done(tmp_path: Path) -> None:
    """
    Full fan-out run writes per-task provenance and marks every stage done.
    """
    stages = ["sample", *fanout_stage_names(2)]
    run = RunDir.create(tmp_path / "runs", stages, run_id="full")
    run_local(
        run,
        sample_args=["--shots", "128", "--seed", "7"],
        fanout=True,
        num_iterations=2,
        num_batches=2,
    )

    for k in range(1, 3):
        for b in range(2):
            assert (run.path / "tasks" / f"iter-{k}-batch" / f"{b}.provenance.json").exists()

    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    for stage in fanout_stage_names(2):
        assert manifest["stages"][stage]["status"] == "done"


@pytest.mark.integration
def test_fanout_slurm_integration() -> None:
    """
    Submit a num_batches=4 fan-out chain on the Slurm testbed.
    """
    if shutil.which("sbatch") is None:
        pytest.skip("sbatch not available")

    run_root = Path(os.environ.get("HYBRID_TEST_RUN_ROOT", "/shared/data/hybrid-runs"))
    env = os.environ.copy()
    env["HYBRID_SQD_NUM_ITERATIONS"] = "2"
    env["HYBRID_SQD_NUM_BATCHES"] = "4"
    proc = subprocess.run(
        [
            "bash",
            str(PATTERN_DIR / "submit.sh"),
            str(run_root),
            "--fanout",
            "--shots",
            "256",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "final reduce job:" in proc.stdout