import json
import signal
import subprocess
import sys

import pytest

from hybrid_patterns import provenance
from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.retry import with_backoff
from hybrid_patterns.rundir import RunDir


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
        with_backoff(
            lambda: (_ for _ in ()).throw(TimeoutError()), attempts=2, sleep=lambda _: None
        )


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


def test_stage_marks_done_and_failed(tmp_path):
    run = RunDir.create(tmp_path, ["a", "b"], run_id="r2")
    with run.stage("a"):
        pass
    with pytest.raises(RuntimeError):
        with run.stage("b"):
            raise RuntimeError("boom")
    stages = run.manifest()["stages"]
    assert stages["a"]["status"] == "done"
    assert stages["b"]["status"] == "failed" and "boom" in stages["b"]["error"]


def test_stage_marks_failed_on_sigterm(tmp_path):
    run = RunDir.create(tmp_path, ["s"], run_id="r3")
    code = (
        "import sys, time\n"
        "from hybrid_patterns.rundir import RunDir\n"
        "with RunDir(sys.argv[1]).stage('s'):\n"
        "    print('ready', flush=True)\n"
        "    time.sleep(60)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(run.path)], stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout.readline().strip() == "ready"
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=30) == 128 + signal.SIGTERM
    entry = run.manifest()["stages"]["s"]
    assert entry["status"] == "failed" and "SIGTERM" in entry["error"]
