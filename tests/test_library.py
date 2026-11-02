import json

import pytest

from hybrid_patterns import provenance
from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.retry import with_backoff
from hybrid_patterns.rundir import RunDir
from hybrid_patterns.slurm import SbatchJob, SlurmError, render_script, submit_chain


def test_atomic_write_roundtrip_and_no_temp_left(tmp_path):
    path = tmp_path / "sub" / "x.json"
    atomic_write_json(path, {"a": 1})
    assert read_json(path) == {"a": 1}
    assert [p.name for p in path.parent.iterdir()] == ["x.json"]


def test_atomic_write_failure_keeps_old_file(tmp_path):
    path = tmp_path / "x.json"
    atomic_write_json(path, {"a": 1})
    with pytest.raises(TypeError):
        atomic_write_json(path, {"a": object()})
    assert read_json(path) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_retry_succeeds_after_transient_failures():
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("blip")
        return "ok"

    assert with_backoff(flaky, attempts=3, base_delay=1, sleep=sleeps.append) == "ok"
    assert sleeps == [1, 2]


def test_retry_gives_up_and_reraises_last():
    with pytest.raises(TimeoutError):
        with_backoff(lambda: (_ for _ in ()).throw(TimeoutError()), attempts=2, sleep=lambda _: None)


def test_retry_does_not_retry_unlisted_errors():
    calls = []

    def bad():
        calls.append(1)
        raise ValueError("bug")

    with pytest.raises(ValueError):
        with_backoff(bad, attempts=5, sleep=lambda _: None)
    assert len(calls) == 1


def test_retry_caps_delay():
    sleeps = []
    with pytest.raises(ConnectionError):
        with_backoff(
            lambda: (_ for _ in ()).throw(ConnectionError()),
            attempts=5,
            base_delay=10,
            max_delay=15,
            sleep=sleeps.append,
        )
    assert sleeps == [10, 15, 15, 15]


def test_render_script_golden():
    job = SbatchJob(
        name="demo",
        command="python -u run.py",
        partition="quantum",
        directives=["--gres=qpu:1", "--qpu=ibm_x"],
        time="00:10:00",
        output="logs/%j.out",
        env={"A": "b c"},
        setup=["source /shared/pyenv/bin/activate"],
    )
    assert render_script(job) == (
        "#!/bin/bash\n"
        "#SBATCH --job-name=demo\n"
        "#SBATCH --partition=quantum\n"
        "#SBATCH --nodes=1\n"
        "#SBATCH --ntasks=1\n"
        "#SBATCH --cpus-per-task=1\n"
        "#SBATCH --time=00:10:00\n"
        "#SBATCH --output=logs/%j.out\n"
        "#SBATCH --gres=qpu:1\n"
        "#SBATCH --qpu=ibm_x\n"
        "\n"
        "set -euo pipefail\n"
        "\n"
        "export A='b c'\n"
        "source /shared/pyenv/bin/activate\n"
        "python -u run.py\n"
    )


class FakeRun:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on, self.n = [], fail_on, 0

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] == "scancel":
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        self.n += 1
        if self.n == self.fail_on:
            return type("R", (), {"returncode": 1, "stdout": "", "stderr": "invalid partition"})()
        return type("R", (), {"returncode": 0, "stdout": f"{100 + self.n};cluster\n", "stderr": ""})()


def test_submit_chain_dependencies():
    run = FakeRun()
    assert submit_chain(["a.sh", "b.sh", "c.sh"], run=run) == ["101", "102", "103"]
    assert run.calls[0] == ["sbatch", "--parsable", "a.sh"]
    assert run.calls[1] == [
        "sbatch", "--parsable", "--dependency=afterok:101", "--kill-on-invalid-dep=yes", "b.sh"
    ]
    assert "--dependency=afterok:102" in run.calls[2]


def test_submit_chain_cancels_earlier_jobs_on_failure():
    run = FakeRun(fail_on=2)
    with pytest.raises(SlurmError, match="invalid partition"):
        submit_chain(["a.sh", "b.sh"], run=run)
    assert run.calls[-1] == ["scancel", "101"]


def test_rundir_manifest_and_status(tmp_path):
    run = RunDir.create(tmp_path, ["sample", "postprocess"], run_id="r1")
    assert run.manifest()["stages"]["sample"]["status"] == "pending"
    run.mark("sample", "failed", error="boom")
    entry = run.manifest()["stages"]["sample"]
    assert entry["status"] == "failed" and entry["error"] == "boom"
    with pytest.raises(FileExistsError):
        RunDir.create(tmp_path, ["sample"], run_id="r1")
    with pytest.raises(ValueError):
        run.mark("sample", "bogus")


def test_provenance_fields_and_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("SLURM_JOB_ID", "42")
    monkeypatch.setenv("QRMI_IBM_QCS_IAM_APIKEY", "SECRET")
    path = tmp_path / "provenance.json"
    provenance.record_stage(path, "sample", backend="aer")
    provenance.record_stage(path, "postprocess")
    data = json.loads(path.read_text())
    assert set(data) == {"sample", "postprocess"}
    assert data["sample"]["backend"] == "aer"
    assert data["sample"]["env"]["SLURM_JOB_ID"] == "42"
    assert data["sample"]["packages"]["qiskit"]
    assert "SECRET" not in path.read_text()
