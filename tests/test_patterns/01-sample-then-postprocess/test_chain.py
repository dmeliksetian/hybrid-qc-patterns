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


def test_executor_sampler_sets_default_shots_explicitly(monkeypatch):
    """
    `HYBRID_BACKEND=ibm-quantum-compute-service` uses `ExecutorSampler(default_shots=...)`.
    """
    sample_mod = _load_module("pattern01_sample_hw", PATTERN_DIR / "sample.py")

    captured: dict[str, object] = {}

    class _FakeCounts:
        def get_counts(self):
            return {"0011": 8, "1100": 8}

    class _FakeJob:
        def result(self):
            return [SimpleNamespace(data=SimpleNamespace(meas=_FakeCounts()))]

    class _FakeExecutorSampler:
        def __init__(self, *, default_shots: int):
            captured["default_shots"] = default_shots

        def run(self, pubs):
            captured["num_pubs"] = len(pubs)
            return _FakeJob()

    fake_qrmi_ibm = SimpleNamespace(ExecutorSampler=_FakeExecutorSampler)
    fake_qrmi_primitives = SimpleNamespace(ibm=fake_qrmi_ibm)
    fake_qrmi = SimpleNamespace(primitives=fake_qrmi_primitives)

    monkeypatch.setitem(sys.modules, "qrmi", fake_qrmi)
    monkeypatch.setitem(sys.modules, "qrmi.primitives", fake_qrmi_primitives)
    monkeypatch.setitem(sys.modules, "qrmi.primitives.ibm", fake_qrmi_ibm)

    counts, backend = sample_mod.sample_siam_counts(
        num_orbitals=2,
        n_alpha=1,
        n_beta=1,
        num_layers=1,
        shots=16,
        seed=3,
        backend="ibm-quantum-compute-service",
    )

    assert backend == "ibm-quantum-compute-service"
    assert captured["default_shots"] == 16
    assert sum(counts.values()) == 16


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
        f'echo "$*" >> "{log_file}"\n'
        'echo "101"\n',
        encoding="utf-8",
    )
    fake_sbatch.chmod(fake_sbatch.stat().st_mode | stat.S_IXUSR)

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["PYTHONPATH"] = str(SRC)

    proc = subprocess.run(
        ["bash", str(PATTERN_DIR / "submit.sh"), str(tmp_path / "runs"), "--shots", "64"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )

    invocations = log_file.read_text(encoding="utf-8").splitlines()
    assert len(invocations) == 2
    assert "--dependency=afterok:101" in invocations[1]
    assert "--kill-on-invalid-dep=yes" in invocations[1]
    assert "run dir:" in proc.stdout
    assert "sample job:" in proc.stdout
    assert "postprocess job:" in proc.stdout