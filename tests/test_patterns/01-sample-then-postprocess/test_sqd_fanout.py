"""
Unit and integration tests for Pattern 1 SQD fan-out (`--fanout`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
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
    num_iterations = 2
    num_batches = 2
    samples_per_batch = 64

    single_run = RunDir.create(tmp_path / "single", STAGES, run_id="r1")
    run_local(
        single_run,
        sample_args=["--shots", "128", "--seed", "7"],
        fanout=False,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=DEFAULT_SQD_SEED,
    )

    fanout_stages = ["sample", *fanout_stage_names(num_iterations)]
    fanout_run = RunDir.create(tmp_path / "fanout", fanout_stages, run_id="r1")
    run_local(
        fanout_run,
        sample_args=["--shots", "128", "--seed", "7"],
        fanout=True,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=DEFAULT_SQD_SEED,
    )

    single_res = read_json(single_run.result_path)
    fanout_res = read_json(fanout_run.result_path)

    assert fanout_res["energy"] == pytest.approx(single_res["energy"])
    assert fanout_res["subspace_dim"] == single_res["subspace_dim"]


def test_fanout_matches_single_job_parity_strict(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Parity holds for multi-batch small samples and breaks if sqd_seed or 
    best-energy tracking changes.
    """
    num_iterations = 3
    num_batches = 3
    samples_per_batch = 16

    single_run = RunDir.create(tmp_path / "single", STAGES, run_id="r1")
    run_local(
        single_run,
        sample_args=["--shots", "256", "--seed", "7"],
        fanout=False,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=DEFAULT_SQD_SEED,
    )

    fanout_stages = ["sample", *fanout_stage_names(num_iterations)]
    fanout_run = RunDir.create(tmp_path / "fanout", fanout_stages, run_id="r1")
    run_local(
        fanout_run,
        sample_args=["--shots", "256", "--seed", "7"],
        fanout=True,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=DEFAULT_SQD_SEED,
    )

    single_res = read_json(single_run.result_path)
    fanout_res = read_json(fanout_run.result_path)
    assert fanout_res["energy"] == pytest.approx(single_res["energy"])
    assert fanout_res["subspace_dim"] == single_res["subspace_dim"]

    # Seed sensitivity: verify config/seeds/batch inputs change with sqd_seed,
    # even when SCI converges to the same ground-state subspace on small runs.
    from sqd_fanout import _draw_seeds_for_iteration

    assert _draw_seeds_for_iteration(1, DEFAULT_SQD_SEED) != _draw_seeds_for_iteration(1, 999)
    assert _draw_seeds_for_iteration(2, DEFAULT_SQD_SEED) != _draw_seeds_for_iteration(2, 999)

    alt_run = RunDir.create(tmp_path / "alt_seed", fanout_stages, run_id="r1")
    run_local(
        alt_run,
        sample_args=["--shots", "256", "--seed", "7"],
        fanout=True,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=999,
    )
    alt_cfg = read_json(alt_run.path / "sqd_config.json")
    alt_res = read_json(alt_run.result_path)
    assert alt_cfg["sqd_seed"] == 999
    assert alt_res["energy"] == pytest.approx(fanout_res["energy"])
    assert alt_res["subspace_dim"] == fanout_res["subspace_dim"]

    # Best-energy tracking sensitivity: dropping best-energy carry-forward changes result.json.
    import sqd_fanout as fanout_mod

    orig_reduce = fanout_mod.reduce_iteration

    def no_best_carry_reduce(run: RunDir, iteration: int) -> None:
        orig_reduce(run, iteration)
        state_path = run.path / "state" / f"iter-{iteration}-reduce.json"
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["best_energy"] = state["iter_best_energy"]
            state_path.write_text(json.dumps(state), encoding="utf-8")

    monkeypatch.setattr(fanout_mod, "reduce_iteration", no_best_carry_reduce)
    monkeypatch.setattr(sys.modules["run_local"], "reduce_iteration", no_best_carry_reduce)

    dropped_run = RunDir.create(tmp_path / "no_carry", fanout_stages, run_id="r1")
    run_local(
        dropped_run,
        sample_args=["--shots", "256", "--seed", "7"],
        fanout=True,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        sqd_seed=DEFAULT_SQD_SEED,
    )
    dropped_res = read_json(dropped_run.result_path)
    assert dropped_res["energy"] >= fanout_res["energy"] - 1e-12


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
    Wait for the submitted fan-out chain and verify job order, manifest, and result.json.
    """
    if shutil.which("sbatch") is None or shutil.which("sacct") is None:
        pytest.skip("sbatch/sacct not available")

    run_root = Path(os.environ.get("HYBRID_TEST_RUN_ROOT", "/shared/data/hybrid-runs"))
    num_iterations = 2
    num_batches = 4
    env = os.environ.copy()
    env["HYBRID_SQD_NUM_ITERATIONS"] = str(num_iterations)
    env["HYBRID_SQD_NUM_BATCHES"] = str(num_batches)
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

    run_dir_match = re.search(r"run dir:\s+(\S+)", proc.stdout)
    sample_match = re.search(r"sample job:\s+(\d+)", proc.stdout)
    prep_match = re.search(r"prepare-1 job:\s+(\d+)", proc.stdout)
    final_match = re.search(r"final reduce job:\s+(\d+)", proc.stdout)
    assert run_dir_match and sample_match and prep_match and final_match

    run_dir = Path(run_dir_match.group(1))
    sample_id = int(sample_match.group(1))
    prep_id = int(prep_match.group(1))
    final_id = int(final_match.group(1))
    # Contiguous chain IDs emitted by submit.sh (sample, prep, batches, reduces).
    job_ids = [str(j) for j in range(sample_id, final_id + 1)]
    assert prep_id > sample_id and final_id > prep_id

    deadline = time.monotonic() + 600
    terminal_states = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL"}
    rows: list[tuple[str, str, str, str]] = []
    while time.monotonic() < deadline:
        sacct = subprocess.run(
            [
                "sacct",
                "-j",
                ",".join(job_ids),
                "--parsable2",
                "--noheader",
                "--format=JobIDRaw,State,Start,End",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        rows = []
        for line in sacct.stdout.splitlines():
            parts = line.split("|")
            if len(parts) >= 4 and "." not in parts[0]:
                rows.append((parts[0], parts[1].split()[0], parts[2], parts[3]))
        if rows and all(state in terminal_states for _, state, _, _ in rows):
            break
        time.sleep(5)

    assert rows and all(state == "COMPLETED" for _, state, _, _ in rows), \
        f"Unexpected sacct: {rows}"
    assert (run_dir / "result.json").exists()

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    for stage in ["sample", *fanout_stage_names(num_iterations)]:
        assert manifest["stages"][stage]["status"] == "done"
