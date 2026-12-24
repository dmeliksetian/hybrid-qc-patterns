"""
Unit tests for Pattern 1 local SQD run, HYBRID_BACKEND, and submit.sh.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from importlib import util
from pathlib import Path
from types import SimpleNamespace

import pytest

import hybrid_patterns.retry as retry_mod
from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC = REPO_ROOT / "src"
PATTERN_DIR = REPO_ROOT / "patterns" / "01-sample-then-postprocess"


def _load_module(name: str, path: Path):
    """
    Load a Python module from `path` under `name`.
    """
    spec = util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_local_sqd_run_produces_samples_result_and_provenance(tmp_path, monkeypatch):
    """
    Running `run_local.py` creates `samples.json`, `result.json`, and `provenance.json`.
    """
    monkeypatch.setenv("HYBRID_BACKEND", "aer")
    run_local_mod = _load_module("pattern01_run_local", PATTERN_DIR / "run_local.py")

    root = tmp_path / "runs"
    run = RunDir.create(root, run_local_mod.STAGES)
    run_local_mod.run_local(
        run,
        sample_args=["--num-orbitals", "2", "--n-alpha", "1", "--n-beta", "1",
                      "--shots", "128", "--seed", "7"],
        postprocess_args=["--num-iterations", "1", "--samples-per-batch", "16",
                           "--num-batches", "1", "--seed", "7"],
    )

    assert run.samples_path.exists()
    assert run.result_path.exists()
    assert run.provenance_path.exists()

    samples = read_json(run.samples_path)
    result = read_json(run.result_path)
    provenance = read_json(run.provenance_path)

    assert samples["backend"] == "aer"
    assert sum(samples["counts"].values()) == 128
    assert "energy" in result and "subspace_dim" in result
    assert "sample" in provenance
    assert "postprocess" in provenance
    assert "service_crn" not in provenance["sample"]
    assert "session_id" not in provenance["sample"]


def test_executor_sampler_transpiles_sets_options_and_retries(monkeypatch, tmp_path):
    """
    Hardware path transpiles, passes options.default_shots, retries once, and logs job_id.
    """
    sample_mod = _load_module("pattern01_sample_hw", PATTERN_DIR / "sample.py")

    captured: dict[str, object] = {"run_calls": 0, "sleeps": [], "seed_transpiler": None}

    class _FakeCounts:
        def get_counts(self):
            return {"000011000111": 8, "111000111000": 8}

    class _FakeJob:
        def job_id(self):
            return "qrmi-job-42"

        def result(self):
            return [SimpleNamespace(data=SimpleNamespace(meas=_FakeCounts()))]

    class _FakeResource:
        def resource_id(self):
            return "ibm_test_qpu"

        def metadata(self):
            return {"session_id": "batch-job-99", "backend_name": "ibm_test_qpu"}

    class _FakeService:
        def resources(self):
            return [_FakeResource()]

    class _FakeBackend:
        name = "ibm_test_qpu"
        target = object()

    class _FakePassManager:
        def run(self, circuit):
            captured["transpiled"] = True
            return circuit

    class _FakeExecutorSampler:
        def __init__(self, backend, *, options):
            captured["backend"] = getattr(backend, "name", None)
            captured["options"] = options

        def run(self, pubs):
            captured["run_calls"] = int(captured["run_calls"]) + 1
            captured["num_pubs"] = len(pubs)
            if captured["run_calls"] == 1:
                raise TimeoutError("transient submit timeout")
            return _FakeJob()

    def _fake_pass_manager(optimization_level, target, seed_transpiler=None):
        captured["seed_transpiler"] = seed_transpiler
        return _FakePassManager()

    monkeypatch.setattr(
        "qiskit.transpiler.preset_passmanagers.generate_preset_pass_manager",
        _fake_pass_manager,
    )
    fake_qrmi_ibm = SimpleNamespace(
        ExecutorSampler=_FakeExecutorSampler,
        get_backend=lambda resource: _FakeBackend(),
    )
    fake_qrmi_primitives = SimpleNamespace(
        QRMIService=_FakeService,
        ibm=fake_qrmi_ibm,
    )
    fake_qrmi = SimpleNamespace(primitives=fake_qrmi_primitives)

    orig_with_backoff = retry_mod.with_backoff

    def _recording_with_backoff(fn, *, sleep=captured["sleeps"].append, **kwargs):
        return orig_with_backoff(fn, sleep=sleep, **kwargs)

    monkeypatch.setitem(sys.modules, "qrmi", fake_qrmi)
    monkeypatch.setitem(sys.modules, "qrmi.primitives", fake_qrmi_primitives)
    monkeypatch.setitem(sys.modules, "qrmi.primitives.ibm", fake_qrmi_ibm)
    monkeypatch.setattr(retry_mod, "with_backoff", _recording_with_backoff)

    run = RunDir.create(tmp_path / "runs", ["sample", "postprocess"])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sample.py",
            "--run-dir",
            str(run.path),
            "--num-orbitals",
            "6",
            "--num-layers",
            "2",
            "--shots",
            "16",
            "--noise-prob",
            "0.01",
            "--seed",
            "42"
        ],
    )
    monkeypatch.setenv("HYBRID_BACKEND", "ibm-quantum-compute-service")
    crn = "crn:v1:bluemix:public:quantum-computing:us-east:a/acc:inst::"
    monkeypatch.setenv("ibm_test_qpu_QRMI_IBM_QCS_SERVICE_CRN", crn)
    sample_mod.main()

    assert captured["transpiled"] is True
    assert captured["options"] == {"default_shots": 16}
    assert captured["run_calls"] == 2
    assert captured["sleeps"] == [1.0]
    assert captured["seed_transpiler"] == 42

    prov = read_json(run.provenance_path)["sample"]
    assert prov["backend"] == "ibm_test_qpu"
    assert prov["job_id"] == "qrmi-job-42"
    assert prov["num_layers"] == 2
    assert prov["noise_prob"] is None
    assert prov["service_crn"] == crn
    assert prov["session_id"] == "batch-job-99"


@pytest.mark.parametrize(
    "crn",
    [
        "crn:v1:bluemix:public:quantum-computing:us-east:a/acc:inst::",
        None,
    ],
)
def test_executor_sampler_service_crn_present_or_null(monkeypatch, tmp_path, crn):
    """Hardware provenance records service_crn when set and null when unset."""
    sample_mod = _load_module(
        f"pattern01_sample_hw_{'set' if crn else 'unset'}",
        PATTERN_DIR / "sample.py",
    )

    class _FakeCounts:
        def get_counts(self):
            return {"000011000111": 8, "111000111000": 8}

    class _FakeJob:
        def job_id(self):
            return "qrmi-job-42"

        def result(self):
            return [SimpleNamespace(data=SimpleNamespace(meas=_FakeCounts()))]

    class _FakeResource:
        def resource_id(self):
            return "ibm_test_qpu"

        def metadata(self):
            return {"session_id": "batch-job-99", "backend_name": "ibm_test_qpu"}

    class _FakeService:
        def resources(self):
            return [_FakeResource()]

    class _FakeBackend:
        name = "ibm_test_qpu"
        target = object()

    class _FakePassManager:
        def run(self, circuit):
            return circuit

    class _FakeExecutorSampler:
        def __init__(self, backend, *, options):
            pass

        def run(self, pubs):
            return _FakeJob()

    monkeypatch.setattr(
        "qiskit.transpiler.preset_passmanagers.generate_preset_pass_manager",
        lambda optimization_level, target, seed_transpiler=None: _FakePassManager(),
    )
    fake_qrmi_ibm = SimpleNamespace(
        ExecutorSampler=_FakeExecutorSampler,
        get_backend=lambda resource: _FakeBackend(),
    )
    fake_qrmi_primitives = SimpleNamespace(
        QRMIService=_FakeService,
        ibm=fake_qrmi_ibm,
    )
    fake_qrmi = SimpleNamespace(primitives=fake_qrmi_primitives)

    monkeypatch.setitem(sys.modules, "qrmi", fake_qrmi)
    monkeypatch.setitem(sys.modules, "qrmi.primitives", fake_qrmi_primitives)
    monkeypatch.setitem(sys.modules, "qrmi.primitives.ibm", fake_qrmi_ibm)

    if crn is None:
        monkeypatch.delenv("ibm_test_qpu_QRMI_IBM_QCS_SERVICE_CRN", raising=False)
    else:
        monkeypatch.setenv("ibm_test_qpu_QRMI_IBM_QCS_SERVICE_CRN", crn)

    run = RunDir.create(tmp_path / "runs", ["sample", "postprocess"])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sample.py",
            "--run-dir",
            str(run.path),
            "--num-orbitals",
            "6",
            "--num-layers",
            "2",
            "--shots",
            "16",
            "--seed",
            "42",
        ],
    )
    monkeypatch.setenv("HYBRID_BACKEND", "ibm-quantum-compute-service")
    sample_mod.main()

    prov = read_json(run.provenance_path)["sample"]
    assert prov["backend"] == "ibm_test_qpu"
    assert prov["job_id"] == "qrmi-job-42"
    assert prov["session_id"] == "batch-job-99"
    assert "service_crn" in prov
    assert prov["service_crn"] == crn


def test_executor_sampler_records_provenance_on_submit_when_result_fails(monkeypatch, tmp_path):
    """
    If job.result() fails/times out after submission, provenance still records job_id and QPU info.
    """
    sample_mod = _load_module("pattern01_sample_hw_fail", PATTERN_DIR / "sample.py")

    class _FakeJob:
        def job_id(self):
            return "qrmi-job-99"

        def result(self):
            raise TimeoutError("cancelled while waiting in queue")

    class _FakeResource:
        def resource_id(self):
            return "ibm_test_qpu"

        def metadata(self):
            return {"session_id": "batch-99", "backend_name": "ibm_test_qpu"}

    class _FakeService:
        def resources(self):
            return [_FakeResource()]

    class _FakeBackend:
        name = "ibm_test_qpu"
        target = object()

    class _FakePassManager:
        def run(self, circuit):
            return circuit

    class _FakeExecutorSampler:
        def __init__(self, backend, *, options):
            pass

        def run(self, pubs):
            return _FakeJob()

    monkeypatch.setattr(
        "qiskit.transpiler.preset_passmanagers.generate_preset_pass_manager",
        lambda optimization_level, target, seed_transpiler=None: _FakePassManager(),
    )
    fake_qrmi_ibm = SimpleNamespace(
        ExecutorSampler=_FakeExecutorSampler,
        get_backend=lambda resource: _FakeBackend(),
    )
    fake_qrmi_primitives = SimpleNamespace(
        QRMIService=_FakeService,
        ibm=fake_qrmi_ibm,
    )
    fake_qrmi = SimpleNamespace(primitives=fake_qrmi_primitives)

    monkeypatch.setitem(sys.modules, "qrmi", fake_qrmi)
    monkeypatch.setitem(sys.modules, "qrmi.primitives", fake_qrmi_primitives)
    monkeypatch.setitem(sys.modules, "qrmi.primitives.ibm", fake_qrmi_ibm)
    monkeypatch.delenv("ibm_test_qpu_QRMI_IBM_QCS_SERVICE_CRN", raising=False)

    run = RunDir.create(tmp_path / "runs", ["sample", "postprocess"])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sample.py",
            "--run-dir",
            str(run.path),
            "--num-orbitals",
            "6",
            "--num-layers",
            "2",
            "--shots",
            "16",
            "--seed",
            "42",
        ],
    )
    monkeypatch.setenv("HYBRID_BACKEND", "ibm-quantum-compute-service")

    with pytest.raises(TimeoutError):
        sample_mod.main()

    prov = read_json(run.provenance_path)["sample"]
    assert prov["backend"] == "ibm_test_qpu"
    assert prov["job_id"] == "qrmi-job-99"
    assert "service_crn" in prov and prov["service_crn"] is None
    assert prov["session_id"] == "batch-99"


def test_submit_sh_against_fake_sbatch(tmp_path):
    """
    `submit.sh` creates the run dir and submits both stages with `afterok` dependency.
    """
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log_file = tmp_path / "sbatch_invocations.log"
    fake_sbatch = fake_bin / "sbatch"
    fake_sbatch.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s | GIT_COMMIT=%s | GIT_DIRTY=%s\\n" "$*" '
        f'"${{HYBRID_GIT_COMMIT-}}" "${{HYBRID_GIT_DIRTY-}}" >> "{log_file}"\n'
        'echo "101"\n',
        encoding="utf-8",
    )
    fake_sbatch.chmod(fake_sbatch.stat().st_mode | stat.S_IXUSR)

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["PYTHONPATH"] = str(SRC)
    env.pop("HYBRID_GIT_COMMIT", None)
    env.pop("HYBRID_GIT_DIRTY", None)

    proc = subprocess.run(
        ["bash", str(PATTERN_DIR / "submit.sh"), str(tmp_path / "runs"), "--shots", "64"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )

    assert log_file.exists(), f"stdout={proc.stdout}\nstderr={proc.stderr}"
    invocations = log_file.read_text(encoding="utf-8").splitlines()
    assert len(invocations) == 2
    assert "--dependency=afterok:101" in invocations[1]
    assert "--kill-on-invalid-dep=yes" in invocations[1]

    parsed = []
    for line in invocations:
        _, commit_part, dirty_part = [p.strip() for p in line.split("|")]
        commit = commit_part.split("=", 1)[1]
        dirty = dirty_part.split("=", 1)[1]
        parsed.append((commit, dirty))

    assert parsed[0][0] != ""
    assert parsed[0][0] == parsed[1][0]
    assert parsed[0][1] in {"0", "1"}
    assert parsed[1][1] in {"0", "1"}
    assert "run dir:" in proc.stdout
    assert "sample job:" in proc.stdout
    assert "postprocess job:" in proc.stdout