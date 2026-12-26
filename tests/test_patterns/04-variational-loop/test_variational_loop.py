"""Unit tests for Pattern 4 checkpointed variational optimization loop."""

import importlib.util
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

PATTERN = Path(__file__).resolve().parents[3] / "patterns" / "04-variational-loop"
EXPECTED_CHECKPOINT_KEYS = {
    "schema_version",
    "run_id",
    "workload",
    "shots",
    "seed",
    "max_iterations",
    "step_size",
    "completed_iterations",
    "next_theta",
    "last",
    "best",
    "converged",
}


def _run(script: str, *args) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PATTERN / script), *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
    )


def _load_pattern_modules():
    def _load(name: str, filename: str):
        spec = importlib.util.spec_from_file_location(name, PATTERN / filename)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    saved_state = sys.modules.get("state")
    try:
        state_mod = _load("pattern04_state", "state.py")
        sys.modules["state"] = state_mod
        optimize_mod = _load("pattern04_optimize", "optimize.py")
        return state_mod, optimize_mod
    finally:
        if saved_state is None:
            sys.modules.pop("state", None)
        else:
            sys.modules["state"] = saved_state


state_mod, optimize_mod = _load_pattern_modules()


def test_stop_and_resume_matches_uninterrupted(tmp_path, monkeypatch):
    full_root = tmp_path / "full"
    full_proc = _run("run_local.py", "--root", full_root, "--run-id", "vqe-demo")
    assert full_proc.returncode == 0, full_proc.stderr
    full_run = RunDir(full_root / "vqe-demo")

    run = RunDir.create(tmp_path / "resumed", ["optimize"], run_id="vqe-demo")
    checkpoint_path = run.path / "checkpoint.json"
    atomic_write_json(checkpoint_path, state_mod.initial_checkpoint("vqe-demo"))

    def stop_after_five(path, obj):
        atomic_write_json(path, obj)
        if Path(path) == checkpoint_path and obj["completed_iterations"] == 5:
            raise RuntimeError("stopped")

    monkeypatch.setattr(optimize_mod, "atomic_write_json", stop_after_five)
    with pytest.raises(RuntimeError, match="stopped"):
        with run.stage("optimize"):
            optimize_mod.optimize(run)

    assert read_json(checkpoint_path)["completed_iterations"] == 5
    assert not run.result_path.exists()

    resume_proc = _run("optimize.py", "--run-dir", run.path)
    assert resume_proc.returncode == 0, resume_proc.stderr
    assert read_json(checkpoint_path) == read_json(full_run.path / "checkpoint.json")
    assert read_json(run.result_path) == read_json(full_run.result_path)


def test_startup_fails_on_missing_or_mismatched_checkpoint(tmp_path):
    missing_run = RunDir.create(tmp_path, ["optimize"], run_id="missing")
    missing_proc = _run("optimize.py", "--run-dir", missing_run.path)
    assert missing_proc.returncode != 0
    assert missing_run.manifest()["stages"]["optimize"]["status"] == "failed"
    assert not missing_run.result_path.exists()

    cases = [
        ("wrong_run_id", {"run_id": "wrong-id"}),
        ("wrong_schema_version", {"schema_version": 2}),
        ("missing_key", None),
        ("wrong_workload", {"workload": "other-v1"}),
        ("invalid_shots", {"shots": 0}),
        ("invalid_seed", {"seed": -1}),
        ("invalid_max_iterations", {"max_iterations": 0}),
        ("invalid_step_size", {"step_size": 0.0}),
    ]
    for name, overrides in cases:
        run = RunDir.create(tmp_path, ["optimize"], run_id=name)
        state = state_mod.initial_checkpoint(name)
        if overrides is None:
            state.pop("next_theta")
        else:
            state.update(overrides)
        atomic_write_json(run.path / "checkpoint.json", state)

        with pytest.raises(ValueError):
            with run.stage("optimize"):
                optimize_mod.optimize(run)
        assert run.manifest()["stages"]["optimize"]["status"] == "failed", name
        assert not run.result_path.exists(), name


def test_fixed_seed_converges_within_0_1_of_pi(tmp_path):
    root = tmp_path / "runs"
    proc = _run("run_local.py", "--root", root, "--run-id", "vqe-demo")
    assert proc.returncode == 0, proc.stderr

    run = RunDir(root / "vqe-demo")
    assert run.manifest()["stages"]["optimize"]["status"] == "done"

    checkpoint = read_json(run.path / "checkpoint.json")
    assert set(checkpoint) == EXPECTED_CHECKPOINT_KEYS

    result = read_json(run.result_path)
    assert set(result) == {"completed_iterations", "last", "best"}
    assert result["completed_iterations"] == checkpoint["completed_iterations"] == 12
    assert result["last"] == checkpoint["last"]
    assert result["best"] == checkpoint["best"]

    assert abs(checkpoint["next_theta"] - math.pi) < 0.1
    assert abs(result["last"]["theta"] - math.pi) < 0.1

    assert run.provenance_path.exists()
    provenance = read_json(run.provenance_path)["optimize"]
    assert provenance["backend"] == "aer_simulator_from(fake_manila)"
    assert provenance["seed"] == 42
    assert provenance["shots"] == 256


def test_per_iteration_seed_increments(tmp_path, monkeypatch):
    seen_seeds = []

    class _FakeJob:
        def __init__(self, angles):
            self._angles = angles

        def result(self):
            evs = [math.cos(angle) for angle in self._angles]
            return [SimpleNamespace(data=SimpleNamespace(evs=evs))]

    class _FakeEstimator:
        def __init__(self):
            self.options = SimpleNamespace(simulator=SimpleNamespace(seed_simulator=None))

        def run(self, pubs):
            seen_seeds.append(self.options.simulator.seed_simulator)
            return _FakeJob(pubs[0][2]["theta"])

    monkeypatch.setattr(
        optimize_mod,
        "_build_estimator",
        lambda seed, shots: (object(), object(), _FakeEstimator(), "fake_backend"),
    )

    run = RunDir.create(tmp_path, ["optimize"], run_id="seed-check")
    atomic_write_json(
        run.path / "checkpoint.json",
        state_mod.initial_checkpoint("seed-check", seed=42, max_iterations=3),
    )

    with run.stage("optimize"):
        optimize_mod.optimize(run)

    assert seen_seeds == [42, 43, 44]
