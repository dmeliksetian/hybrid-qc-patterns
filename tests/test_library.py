import json
import signal
import subprocess
import sys

import pytest

from hybrid_patterns import provenance
from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.retry import with_backoff
from hybrid_patterns.rundir import RunDir

needs_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="sends a real SIGTERM to a subprocess; Windows has no POSIX signals, use WSL2",
)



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


@needs_posix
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


def _spawn_tasks(run, stage, ids, body):
    code = (
        "import sys\n"
        "from hybrid_patterns.rundir import RunDir\n"
        "run, task = RunDir(sys.argv[1]), sys.argv[2]\n"
        f"with run.stage({stage!r}, task=task):\n"
        f"    {body}\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(run.path), str(i)]) for i in ids
    ]
    return [p.wait(timeout=60) for p in procs]


def test_parallel_tasks_lose_no_updates(tmp_path):
    run = RunDir.create(tmp_path, ["fan"], run_id="r4")
    before = run.manifest_path.read_text()
    assert _spawn_tasks(run, "fan", range(24), "pass") == [0] * 24
    tasks = run.tasks("fan")
    assert sorted(tasks, key=int) == [str(i) for i in range(24)]
    assert {t["status"] for t in tasks.values()} == {"done"}
    assert run.manifest_path.read_text() == before  # array tasks never touch the manifest


@needs_posix
def test_task_failure_and_sigterm_recorded_in_own_file(tmp_path):
    run = RunDir.create(tmp_path, ["fan"], run_id="r5")
    assert _spawn_tasks(run, "fan", [0], "raise RuntimeError('bad')") != [0]
    assert run.tasks("fan")["0"]["status"] == "failed"
    code = (
        "import sys, time\n"
        "from hybrid_patterns.rundir import RunDir\n"
        "with RunDir(sys.argv[1]).stage('fan', task=1):\n"
        "    print('ready', flush=True)\n"
        "    time.sleep(60)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(run.path)], stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout.readline().strip() == "ready"
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=30)
    assert "SIGTERM" in run.tasks("fan")["1"]["error"]


def test_summarize_done(tmp_path):
    run = RunDir.create(tmp_path, ["fan"], run_id="r6")
    for i in range(3):
        run.mark_task("fan", i, "done")
    counts = run.summarize("fan", expected=3)
    assert counts == {"total": 3, "done": 3, "failed": 0, "running": 0, "missing": 0}
    entry = run.manifest()["stages"]["fan"]
    assert entry["status"] == "done" and entry["tasks"] == counts


def test_summarize_fails_on_failed_running_and_missing(tmp_path):
    run = RunDir.create(tmp_path, ["fan"], run_id="r7")
    run.mark_task("fan", 0, "done")
    run.mark_task("fan", 1, "failed", error="x")
    run.mark_task("fan", 2, "running")  # task 3 never wrote a file
    with pytest.raises(RuntimeError, match="3 of 4"):
        run.summarize("fan", expected=4)
    entry = run.manifest()["stages"]["fan"]
    assert entry["status"] == "failed" and entry["not_done"] == ["1", "2", "3"]
    assert entry["tasks"] == {"total": 4, "done": 1, "failed": 1, "running": 1, "missing": 1}


def test_summarize_accepts_explicit_ids(tmp_path):
    run = RunDir.create(tmp_path, ["fan"], run_id="r8")
    for i in (1, 5):
        run.mark_task("fan", i, "done")
    assert run.summarize("fan", expected=[1, 5])["done"] == 2


def test_summarize_does_not_depend_on_directory_listing(tmp_path, monkeypatch):
    run = RunDir.create(tmp_path, ["fan"], run_id="r9")
    for i in range(3):
        run.mark_task("fan", i, "done")
    # Simulate a stale listing on a shared mount: the files exist but glob finds nothing.
    monkeypatch.setattr("pathlib.Path.glob", lambda self, pattern: iter(()))
    assert run.tasks("fan") == {}  # tasks() does depend on the listing
    counts = run.summarize("fan", expected=3)
    assert counts == {"total": 3, "done": 3, "failed": 0, "running": 0, "missing": 0}


@pytest.mark.parametrize("task, name", [(0, "0"), (7, "7"), ("12", "12"), ("007", "7")])
def test_task_path_accepts_job_array_ids(tmp_path, task, name):
    run = RunDir.create(tmp_path, ["fan"], run_id="r10")
    assert run.task_path("fan", task) == run.path / "tasks" / "fan" / f"{name}.json"


@pytest.mark.parametrize("task", [-1, "-1", "../x", "", "1/2", "1.5", " 1", "²", None, True])
def test_task_path_rejects_bad_task_ids(tmp_path, task):
    run = RunDir.create(tmp_path, ["fan"], run_id="r11")
    with pytest.raises(ValueError, match="task id"):
        run.task_path("fan", task)
    with pytest.raises(ValueError):
        run.mark_task("fan", task, "done")


@pytest.mark.parametrize("stage", ["a/b", "..", ".", "", "../x", "a\\b"])
def test_task_path_rejects_bad_stage_names(tmp_path, stage):
    run = RunDir.create(tmp_path, ["fan"], run_id="r12")
    with pytest.raises(ValueError, match="stage"):
        run.task_path(stage, 0)
    with pytest.raises(ValueError):
        run.tasks(stage)
    assert not (tmp_path / "tasks").exists() and not (run.path / "tasks").exists()


def _rundir_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, "-m", "hybrid_patterns.rundir", *args],
        capture_output=True, text=True, cwd=cwd, check=False,
    )


def test_rundir_cli_new_creates_and_prints_absolute_path(tmp_path):
    out = _rundir_cli("new", "runs", "a", "b", "--run-id", "r1", cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    path = out.stdout.strip()
    assert path == str((tmp_path / "runs" / "r1").resolve())
    run = RunDir(path)
    assert run.logs_dir.is_dir()
    stages = run.manifest()["stages"]
    assert list(stages) == ["a", "b"]
    assert {s["status"] for s in stages.values()} == {"pending"}


def test_rundir_cli_new_refuses_existing_run_id(tmp_path):
    assert _rundir_cli("new", str(tmp_path), "a", "--run-id", "r1").returncode == 0
    again = _rundir_cli("new", str(tmp_path), "a", "--run-id", "r1")
    assert again.returncode != 0 and "FileExistsError" in again.stderr


def test_rundir_cli_needs_root_and_a_stage(tmp_path):
    assert _rundir_cli("new", str(tmp_path)).returncode != 0
