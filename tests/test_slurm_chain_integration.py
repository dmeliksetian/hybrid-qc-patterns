"""Integration test: the helpers drive a real two-stage Slurm chain.

Run on the testbed login node (see docs/testing-on-the-testbed.md):

    PYTHONPATH=src pytest -m integration

The checkout must live under /shared so every node sees it. Stages are generic and need
no QPU: stage "a" writes a file, stage "b" reads it.
"""

import os
import shlex
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir
from hybrid_patterns.slurm import SbatchJob, render_script, submit_chain

pytestmark = pytest.mark.integration

SRC = Path(__file__).resolve().parents[1] / "src"
ROOT = Path(os.environ.get("HYBRID_TEST_RUNS_ROOT", "/shared/data/hybrid-runs"))
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY")
TIMEOUT_S = 180

STAGE_A = """
import sys
from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir
run = RunDir(sys.argv[1])
run.mark("a", "running")
if sys.argv[2] == "fail":
    run.mark("a", "failed", error="requested")
    sys.exit(1)
atomic_write_json(run.path / "a.json", {"x": 41})
run.mark("a", "done")
"""

STAGE_B = """
import sys
from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir
run = RunDir(sys.argv[1])
run.mark("b", "running")
atomic_write_json(run.path / "b.json", {"x": read_json(run.path / "a.json")["x"] + 1})
run.mark("b", "done")
"""


@pytest.fixture(autouse=True)
def _need_slurm():
    if shutil.which("sbatch") is None:
        pytest.skip("sbatch not found; run this on the testbed login node")
    if not SRC.is_relative_to("/shared"):
        pytest.skip("checkout must be under /shared so compute nodes can see it")


@pytest.fixture
def run_dir():
    run = RunDir.create(ROOT, ["a", "b"], run_id=f"it-{uuid.uuid4().hex[:8]}")
    yield run
    shutil.rmtree(run.path, ignore_errors=True)


def _submit(run, mode):
    """Submit the chain; return (job ids, sacct start time just before submission)."""
    since = (datetime.now() - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S")
    setup = ["source /shared/pyenv/bin/activate", f"export PYTHONPATH={shlex.quote(str(SRC))}"]
    scripts = []
    for name, code, extra in (("a", STAGE_A, mode), ("b", STAGE_B, "")):
        job = SbatchJob(
            name=f"it-{name}",
            command=f"python -c {shlex.quote(code)} {shlex.quote(str(run.path))} {extra}".strip(),
            output=f"{run.logs_dir}/%j-{name}.out",
            error=f"{run.logs_dir}/%j-{name}.err",
            setup=setup,
        )
        path = run.scripts_dir / f"{name}.sbatch"
        path.write_text(render_script(job))
        scripts.append(path)
    return submit_chain(scripts), since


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


def test_chain_runs_in_order(run_dir):
    ids, since = _submit(run_dir, "ok")
    a, b = ids
    rows = _wait(ids, since)
    assert rows[a][1] == "COMPLETED" and rows[b][1] == "COMPLETED", rows
    assert read_json(run_dir.path / "b.json") == {"x": 42}
    assert {s["status"] for s in run_dir.manifest()["stages"].values()} == {"done"}
    fmt = "%Y-%m-%dT%H:%M:%S"
    assert datetime.strptime(rows[b][2], fmt) >= datetime.strptime(rows[a][3], fmt)


def test_failed_first_stage_cancels_second(run_dir):
    ids, since = _submit(run_dir, "fail")
    a, b = ids
    rows = _wait(ids, since)
    assert rows[a][1] == "FAILED", rows
    assert rows[b][1].startswith("CANCELLED"), rows
    assert not (run_dir.path / "b.json").exists()
    stages = run_dir.manifest()["stages"]
    assert stages["a"]["status"] == "failed" and stages["b"]["status"] == "pending"
