"""
Integration tests: patterns/01-sample-then-postprocess/submit.sh on Slurm.

Run on the testbed login node (see docs/testing-on-the-testbed.md):

    PYTHONPATH=src pytest -m integration

The checkout must live under /shared so every node sees it. No QPU is needed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

pytestmark = pytest.mark.integration

SRC = Path(__file__).resolve().parents[3] / "src"
PATTERN_DIR = SRC.parent / "patterns" / "01-sample-then-postprocess"
ROOT = Path(os.environ.get("HYBRID_TEST_RUNS_ROOT", "/shared/data/hybrid-runs"))
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY")
TIMEOUT_S = 180


@pytest.fixture(autouse=True)
def _need_slurm():
    if shutil.which("sbatch") is None:
        pytest.skip("sbatch not found; run this on the testbed login node")
    if not SRC.is_relative_to("/shared"):
        pytest.skip("checkout must be under /shared so compute nodes can see it")


@pytest.fixture
def root():
    path = ROOT / f"it-p01-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _submit(root: Path, *sample_args: str) -> tuple[RunDir, list[str], str]:
    """
    Run submit.sh; return (RunDir, [sample_id, post_id], sacct since).
    """
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    out = subprocess.run(
        ["bash", str(PATTERN_DIR / "submit.sh"), str(root), *sample_args],
        capture_output=True,
        text=True,
        check=True,
        env={
            **os.environ,
            "PYTHONPATH": str(SRC),
            "HYBRID_BACKEND": "aer",
        },
    ).stdout
    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    ids = [
        re.search(rf"^{k} job: (\d+)$", out, re.MULTILINE).group(1)
        for k in ("sample", "postprocess")
    ]
    return run, ids, since


def _sacct(ids: list[str], since: str) -> dict[str, list[str]]:
    # `-S` avoids matching stale rows if job IDs reset after a cluster restart.
    out = subprocess.run(
        [
            "sacct",
            "-X",
            "-n",
            "-P",
            "-S",
            since,
            "-j",
            ",".join(ids),
            "--format=JobID,State,Start,End",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {line.split("|")[0]: line.split("|") for line in out.splitlines() if line}


def _wait(ids: list[str], since: str) -> dict[str, list[str]]:
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        rows = _sacct(ids, since)
        if len(rows) == len(ids) and all(
            r[1].startswith(TERMINAL) for r in rows.values()
        ):
            return rows
        time.sleep(2)
    pytest.fail(f"jobs {ids} not finished after {TIMEOUT_S}s: {_sacct(ids, since)}")


def test_sqd_chain_runs_in_order(root: Path):
    """
    Sample and SQD postprocess run in order and satisfy variational bound.
    """
    run, ids, since = _submit(
        root,
        "--num-orbitals",
        "2",
        "--n-alpha",
        "1",
        "--n-beta",
        "1",
        "--shots",
        "128",
        "--seed",
        "7",
    )
    sample_id, post_id = ids
    rows = _wait(ids, since)

    assert rows[sample_id][1] == "COMPLETED", rows
    assert rows[post_id][1] == "COMPLETED", rows
    assert datetime.fromisoformat(rows[post_id][2]) >= datetime.fromisoformat(
        rows[sample_id][3]
    )

    assert run.samples_path.exists()
    assert run.result_path.exists()
    assert run.provenance_path.exists()

    samples = read_json(run.samples_path)
    result = read_json(run.result_path)
    assert samples["backend"] == "aer"
    assert sum(samples["counts"].values()) == 128
    assert result["energy"] >= result["exact_energy"] - 1e-9
    assert result["subspace_dim"] >= 1
    assert {s["status"] for s in run.manifest()["stages"].values()} == {"done"}


def test_sqd_failed_sample_cancels_postprocess(root: Path):
    """
    A failing sample stage (0 shots) cancels the dependent afterok postprocess job.
    """
    run, ids, since = _submit(root, "--shots", "0")
    sample_id, post_id = ids
    rows = _wait(ids, since)

    assert rows[sample_id][1] == "FAILED", rows
    assert rows[post_id][1].startswith("CANCELLED"), rows
    assert not run.result_path.exists()

    stages = run.manifest()["stages"]
    assert stages["sample"]["status"] == "failed"
    assert stages["postprocess"]["status"] == "pending"