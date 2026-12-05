"""Integration test: examples/two_stage_chain/submit.sh drives a real Slurm chain.

Run on the testbed login node (see docs/testing-on-the-testbed.md):

    PYTHONPATH=src pytest -m integration

The checkout must live under /shared so every node sees it. No QPU is needed.
"""

import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta
from math import ceil, pi
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

pytestmark = pytest.mark.integration

SRC = Path(__file__).resolve().parents[1] / "src"
EXAMPLE = SRC.parent / "examples" / "two_stage_chain"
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
    path = ROOT / f"it-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _submit(root, *sample_args):
    """Run submit.sh; return (RunDir, job ids, sacct start time just before submission)."""
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    out = subprocess.run(
        ["bash", str(EXAMPLE / "submit.sh"), str(root), *sample_args],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    ).stdout
    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    ids = [
        re.search(rf"^{k} job: (\d+)$", out, re.MULTILINE).group(1)
        for k in ("sample", "postprocess")
    ]
    return run, ids, since


def _sacct(ids, since):
    # `since` matters: after a cluster restart job ids restart at 1 while slurmdbd keeps
    # the old rows, so without -S a lookup by id can return a previous run's records.
    out = subprocess.run(
        ["sacct", "-X", "-n", "-P", "-S", since, "-j", ",".join(ids),
         "--format=JobID,State,Start,End"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {line.split("|")[0]: line.split("|") for line in out.splitlines() if line}


def _wait(ids, since):
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        rows = _sacct(ids, since)
        if len(rows) == len(ids) and all(r[1].startswith(TERMINAL) for r in rows.values()):
            return rows
        time.sleep(2)
    pytest.fail(f"jobs {ids} not finished after {TIMEOUT_S}s: {_sacct(ids, since)}")


def test_chain_runs_in_order(root):
    run, ids, since = _submit(root)
    a, b = ids
    rows = _wait(ids, since)
    assert rows[a][1] == "COMPLETED" and rows[b][1] == "COMPLETED", rows
    assert read_json(run.result_path)["ghz_weight"] == 1.0
    assert {s["status"] for s in run.manifest()["stages"].values()} == {"done"}
    # sacct prints naive local time for both fields, so they compare like with like.
    assert datetime.fromisoformat(rows[b][2]) >= datetime.fromisoformat(rows[a][3])


def test_failed_first_stage_cancels_second(root):
    run, ids, since = _submit(root, "--num-qubits", "0")  # sample.py fails on 0 qubits
    a, b = ids
    rows = _wait(ids, since)
    assert rows[a][1] == "FAILED", rows
    assert rows[b][1].startswith("CANCELLED"), rows
    assert not run.result_path.exists()
    stages = run.manifest()["stages"]
    assert stages["sample"]["status"] == "failed" and stages["postprocess"]["status"] == "pending"


def test_job_example_array_fan_out(root):
    """Array tasks write per-task status; collect folds it into the manifest."""
    fan = SRC.parent / "examples" / "array_fan_out"
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    out = subprocess.run(
        ["bash", str(fan / "submit.sh"), str(root), "6", "--shots", "16"],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    ).stdout
    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    collect = re.search(r"^collect job: (\d+)$", out, re.MULTILINE).group(1)
    rows = _wait([collect], since)
    assert rows[collect][1] == "COMPLETED", rows
    stages = run.manifest()["stages"]
    assert stages["fanout"]["status"] == "done" and stages["fanout"]["tasks"]["done"] == 6
    assert len(run.tasks("fanout")) == 6
    assert read_json(run.result_path)["tasks"] == 6


def test_job_example_array_failed_tasks_are_recorded(root):
    """afterany: collect still runs when tasks fail, records it, and exits non-zero."""
    fan = SRC.parent / "examples" / "array_fan_out"
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    out = subprocess.run(
        ["bash", str(fan / "submit.sh"), str(root), "3", "--num-qubits", "0"],  # every task fails
        capture_output=True, text=True, check=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    ).stdout
    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    collect = re.search(r"^collect job: (\d+)$", out, re.MULTILINE).group(1)
    rows = _wait([collect], since)
    assert rows[collect][1] == "FAILED", rows
    entry = run.manifest()["stages"]["fanout"]
    assert entry["status"] == "failed" and entry["not_done"] == ["0", "1", "2"]
    assert {t["status"] for t in run.tasks("fanout").values()} == {"failed"}
    assert not run.result_path.exists()


def test_job_array_fan_out(root):
    """Array tasks write per-task status; collect folds it into the manifest."""
    fan = SRC.parent / "patterns" / "02-batch-fan-out"
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    chunk_size = 5
    out = subprocess.run(
        ["bash", str(fan / "submit.sh"), str(root), str(chunk_size), "--shots", "512"],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    ).stdout

    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    collect = re.search(r"^collect job: (\d+)$", out, re.MULTILINE).group(1)
    rows = _wait([collect], since)
    assert rows[collect][1] == "COMPLETED", rows

    stages = run.manifest()["stages"]
    grid = read_json(run.path / "grid.json")
    points = grid["points"]
    expected_tasks = ceil(len(points) / chunk_size)
    assert stages["chunk"]["status"] == "done"
    assert stages["chunk"]["tasks"]["done"] == expected_tasks

    result = read_json(run.result_path)
    result_grid = result["grid"]
    gamma_count, beta_count = grid["shape"]
    assert len(result_grid) == gamma_count
    assert all(len(row) == beta_count for row in result_grid)
    angles = [[point["gamma"], point["beta"]] for row in result_grid for point in row]
    assert angles == points

    best = result["best_point"]
    assert (best["gamma"], best["beta"]) == pytest.approx((pi / 2, pi / 8))


def test_collect_fails_when_chunk_statuses_are_missing(root):
    """Collect records missing chunk statuses when workers reject zero shots."""
    fan = SRC.parent / "patterns" / "02-batch-fan-out"
    since = (datetime.now().astimezone() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    chunk_size = 5
    out = subprocess.run(
        ["bash", str(fan / "submit.sh"), str(root), str(chunk_size), "--shots", "0"],
        capture_output=True, text=True, check=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    ).stdout
    run = RunDir(re.search(r"^run dir: (.+)$", out, re.MULTILINE).group(1))
    collect = re.search(r"^collect job: (\d+)$", out, re.MULTILINE).group(1)
    rows = _wait([collect], since)
    assert rows[collect][1] == "FAILED", rows

    grid = read_json(run.path / "grid.json")
    expected_tasks = ceil(len(grid["points"]) / chunk_size)
    stages = run.manifest()["stages"]
    assert stages["collect"]["status"] == "failed"
    assert stages["chunk"]["status"] == "failed"
    assert stages["chunk"]["not_done"] == [str(task_id) for task_id in range(expected_tasks)]
    assert not run.tasks("chunk")
    assert not run.result_path.exists()
