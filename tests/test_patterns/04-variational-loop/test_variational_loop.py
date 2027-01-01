"""Unit tests for Pattern 4 checkpointed variational optimization loop."""

import importlib.util
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

SRC = Path(__file__).resolve().parents[3] / "src"
PATTERN = SRC.parent / "patterns" / "04-variational-loop"
needs_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs submit.sh with bash and a fake sbatch; on Windows use WSL2",
)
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


def _submit_env(base_env: dict[str, str], **overrides: str) -> dict[str, str]:
    # Strip caller overrides so tests always start from defaults and test git provenance capture.
    drop = {"MAX_ITERATIONS", "RUN_ID", "PARTITION", "HYBRID_GIT_COMMIT", "HYBRID_GIT_DIRTY"}
    env = {k: v for k, v in base_env.items() if k not in drop}
    env["PYTHONPATH"] = str(SRC)
    env.update(overrides)
    # Keep pytest's Python on PATH (when .venv isn't activated) at index 1 so fake sbatch wins.
    py_dir = str(Path(sys.executable).parent)
    parts = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
    if py_dir not in parts:
        parts.insert(1 if parts else 0, py_dir)
        env["PATH"] = os.pathsep.join(parts)
    return env


def _run_submit(*args: str, env: dict[str, str], cwd: Path | None = None):
    return subprocess.run(
        ["bash", str(PATTERN / "submit.sh"), *args],
        cwd=cwd, env=env, capture_output=True, text=True, check=False,
    )


def _make_sbatch(tmp_path: Path, first_id: int = 301):
    # Fake sbatch saves one NUL-delimited record per call: (RUN_DIR, GIT_COMMIT, GIT_DIRTY, *argv).
    # NUL separation preserves spaces inside paths and arguments.
    bin_dir, calls_dir = tmp_path / "bin", tmp_path / "calls"
    bin_dir.mkdir()
    calls_dir.mkdir()
    # Each call counts prior .rec files (nullglob gives 0 when empty), writes NUL-delimited
    # env vars + "$@" to $n.rec so spaces aren't split, and echoes fake job ID (first_id + n - 1).
    sbatch = bin_dir / "sbatch"
    sbatch.write_text(
        "#!/bin/bash\n"
        '[ -f "${RUN_DIR-}/checkpoint.json" ] || '
        '{ echo "missing checkpoint.json before sbatch" >&2; exit 1; }\n'
        "shopt -s nullglob\n"
        f'files=("{calls_dir}"/*.rec)\n'
        "n=$(( ${#files[@]} + 1 ))\n"
        'printf "%s\\0" "${RUN_DIR-}" "${HYBRID_GIT_COMMIT-}" "${HYBRID_GIT_DIRTY-}" "$@" \\\n'
        f'    > "{calls_dir}/$n.rec"\n'
        f"echo $(( {first_id} + n - 1 ))\n"
    )
    sbatch.chmod(0o755)
    env = _submit_env(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")

    def read_calls():
        files = sorted(calls_dir.glob("*.rec"), key=lambda p: int(p.stem))
        rows = [[x.decode() for x in p.read_bytes().split(b"\0")[:-1]] for p in files]
        return [(r[0], r[1], r[2], r[3:]) for r in rows]

    return env, read_calls


def test_sbatch_file_has_headers():
    text = (PATTERN / "optimize.sbatch").read_text()
    for expected in (
        "#SBATCH --job-name=optimize",
        "#SBATCH --partition=normal",
        "#SBATCH --time=",
        "set -euo pipefail",
        'exec python -u optimize.py --run-dir "$RUN_DIR"',
    ):
        assert expected in text


@needs_posix
def test_submit_writes_checkpoint_and_submits_job(tmp_path):
    env, read_calls = _make_sbatch(tmp_path)

    # Default run: unset env vars fall back to partition=normal and state.DEFAULT_MAX_ITERATIONS.
    default_root = tmp_path / "default"
    proc = _run_submit(str(default_root), env=env)
    assert proc.returncode == 0, proc.stderr
    (default_path,) = default_root.iterdir()
    default_run = RunDir(default_path)
    assert default_run.logs_dir.is_dir()
    assert default_run.manifest()["stages"] == {"optimize": {"status": "pending"}}
    assert read_json(default_run.path / "checkpoint.json") == state_mod.initial_checkpoint(
        default_run.run_id
    )

    custom_root = tmp_path / "custom"
    custom_env = _submit_env(env, MAX_ITERATIONS="20", RUN_ID="vqe-custom", PARTITION="debug")
    custom_proc = _run_submit(
        str(custom_root), "--time", "00:01:00", "--comment=hello world", env=custom_env
    )
    assert custom_proc.returncode == 0, custom_proc.stderr
    custom_run = RunDir(custom_root / "vqe-custom")
    assert read_json(custom_run.path / "checkpoint.json") == state_mod.initial_checkpoint(
        "vqe-custom", max_iterations=20
    )
    assert f"run dir: {custom_run.path}" in custom_proc.stdout
    assert "optimize job: 302" in custom_proc.stdout

    default_call, (run_dir, git_commit, git_dirty, argv) = read_calls()
    assert default_call[3] == [
        "--parsable",
        "--partition=normal",
        f"--job-name=optimize-{default_run.run_id}",
        "--dependency=singleton",
        f"--output={default_run.logs_dir}/%j-optimize.out",
        "optimize.sbatch",
    ]
    assert run_dir == str(custom_run.path) and git_commit and git_dirty in {"0", "1"}
    # sbatch flags (like --time) must come before optimize.sbatch to override #SBATCH lines.
    # Never pass --export on the testbed (it crashes slurmd with clone: Operation not permitted).
    assert argv == [
        "--parsable",
        "--partition=debug",
        "--job-name=optimize-vqe-custom",
        "--dependency=singleton",
        f"--output={custom_run.logs_dir}/%j-optimize.out",
        "--time",
        "00:01:00",
        "--comment=hello world",
        "optimize.sbatch",
    ]


@needs_posix
def test_submit_propagates_sbatch_failure(tmp_path, fake_slurm):
    env = _submit_env(fake_slurm(301, fail_on=1))
    proc = _run_submit(str(tmp_path / "runs"), env=env)
    assert proc.returncode != 0
    assert "sbatch: error: fake" in proc.stderr
    assert "run dir:" not in proc.stdout
    assert "optimize job:" not in proc.stdout


@needs_posix
@pytest.mark.parametrize("root", ["runs", "runs with spaces"])
def test_submit_relative_paths_and_spaces(tmp_path, root):
    # submit.sh cds into its own directory; relative ROOT/--resume paths must stay at caller's cwd.
    env, read_calls = _make_sbatch(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()

    proc = _run_submit(root, env=env, cwd=caller)
    assert proc.returncode == 0, proc.stderr
    (run_path,) = (caller / root).iterdir()
    assert not (PATTERN / root).exists()
    assert f"run dir: {run_path.resolve()}" in proc.stdout

    RunDir(run_path).mark("optimize", "failed", error="terminated by signal 15 (SIGTERM)")
    res = _run_submit(
        "--resume", str(run_path.relative_to(caller)), "--time=00:05:00", env=env, cwd=caller
    )
    assert res.returncode == 0, res.stderr

    first, second = read_calls()
    expected_name = f"--job-name=optimize-{run_path.name}"
    expected_out = f"--output={run_path.resolve()}/logs/%j-optimize.out"
    assert first[0] == second[0] == str(run_path.resolve())
    # Initial and --resume submissions must share the same per-run --job-name and singleton flag.
    for call in (first, second):
        assert expected_name in call[3]
        assert "--dependency=singleton" in call[3]
        assert expected_out in call[3]
    assert second[3][-2:] == ["--time=00:05:00", "optimize.sbatch"]


@needs_posix
def test_submit_resume_allows_failed_and_missing_result(tmp_path):
    env, read_calls = _make_sbatch(tmp_path, first_id=501)
    runs = tmp_path / "runs"

    # Normal recovery after timeout/scancel: checkpoint.json must be left untouched.
    failed = RunDir.create(runs, ["optimize"], run_id="failed")
    partial_cp = {
        **state_mod.initial_checkpoint("failed", max_iterations=12),
        "completed_iterations": 5, "next_theta": 2.1,
        "last": {"theta": 1.9, "energy": -0.3}, "best": {"theta": 1.9, "energy": -0.3},
    }
    atomic_write_json(failed.path / "checkpoint.json", partial_cp)
    failed.mark("optimize", "failed", error="terminated by signal 15 (SIGTERM)")
    p1 = _run_submit("--resume", str(failed.path), env=env)
    assert p1.returncode == 0 and read_json(failed.path / "checkpoint.json") == partial_cp
    assert f"run dir: {failed.path}" in p1.stdout and "optimize job: 501" in p1.stdout

    # Also allow resume if the loop finished all iterations but died before writing result.json.
    no_result = RunDir.create(runs, ["optimize"], run_id="no-result")
    done_cp = {
        **state_mod.initial_checkpoint("no-result", max_iterations=1),
        "completed_iterations": 1,
        "last": {"theta": 1.0, "energy": 0.5}, "best": {"theta": 1.0, "energy": 0.5},
    }
    atomic_write_json(no_result.path / "checkpoint.json", done_cp)
    no_result.mark("optimize", "done")
    p2 = _run_submit("--resume", str(no_result.path), env=env)
    assert p2.returncode == 0 and "optimize job: 502" in p2.stdout
    assert sorted(p.name for p in runs.iterdir()) == ["failed", "no-result"]
    first, second = read_calls()
    assert first[3] == [
        "--parsable",
        "--partition=normal",
        "--job-name=optimize-failed",
        "--dependency=singleton",
        f"--output={failed.logs_dir}/%j-optimize.out",
        "optimize.sbatch",
    ]
    assert second[3] == [
        "--parsable",
        "--partition=normal",
        "--job-name=optimize-no-result",
        "--dependency=singleton",
        f"--output={no_result.logs_dir}/%j-optimize.out",
        "optimize.sbatch",
    ]


@needs_posix
def test_submit_resume_allows_running_status(tmp_path):
    # A SIGKILL/OOM leaves manifest.json at "running"; singleton lets Slurm decide if it ended.
    env, read_calls = _make_sbatch(tmp_path, first_id=601)
    killed = RunDir.create(tmp_path / "runs", ["optimize"], run_id="killed")
    partial_cp = {
        **state_mod.initial_checkpoint("killed", max_iterations=12),
        "completed_iterations": 5, "next_theta": 2.1,
        "last": {"theta": 1.9, "energy": -0.3}, "best": {"theta": 1.9, "energy": -0.3},
    }
    atomic_write_json(killed.path / "checkpoint.json", partial_cp)
    killed.mark("optimize", "running")

    proc = _run_submit("--resume", str(killed.path), env=env)
    # Leave checkpoint.json intact and pass the per-run --job-name with --dependency=singleton.
    assert proc.returncode == 0, proc.stderr
    assert read_json(killed.path / "checkpoint.json") == partial_cp
    assert f"run dir: {killed.path}" in proc.stdout and "optimize job: 601" in proc.stdout
    (call,) = read_calls()
    assert call[0] == str(killed.path)
    assert call[3] == [
        "--parsable",
        "--partition=normal",
        "--job-name=optimize-killed",
        "--dependency=singleton",
        f"--output={killed.logs_dir}/%j-optimize.out",
        "optimize.sbatch",
    ]


@needs_posix
def test_submit_rejects_invalid_args_and_env(tmp_path, fake_slurm):
    env = _submit_env(fake_slurm(401))
    caller, cases = tmp_path / "caller", tmp_path / "cases"
    caller.mkdir()
    valid = RunDir.create(cases, ["optimize"], run_id="valid")
    atomic_write_json(valid.path / "checkpoint.json", state_mod.initial_checkpoint("valid"))
    valid.mark("optimize", "failed", error="stopped")

    # CLI usage and --resume env conflicts must exit 2 before creating any directory.
    for args, extra in (
        ([], {}), (["--help"], {}), (["--time=00:01:00", str(tmp_path / "unused")], {}),
        (["--resume"], {}), (["--resume", "--time=00:01:00", str(valid.path)], {}),
        (["--resume", str(valid.path)], {"MAX_ITERATIONS": "5"}),
        (["--resume", str(valid.path)], {"RUN_ID": "other"}),
    ):
        proc = _run_submit(*args, env=_submit_env(env, **extra), cwd=caller)
        assert proc.returncode == 2, (args, extra, proc.stderr)
    assert list(caller.iterdir()) == []

    # Bad new-mode settings fail cleanly (no traceback) and leave no orphan run directories.
    bad_max, bad_id = tmp_path / "bad-max", tmp_path / "bad-id"
    for root, extra in (
        *((bad_max, {"MAX_ITERATIONS": v}) for v in ("abc", "0", "-1")),
        *((bad_id, {"RUN_ID": v}) for v in ("../x", "a/b", ".", "..")),
        (cases, {"RUN_ID": "valid"}),
    ):
        proc = _run_submit(str(root), env=_submit_env(env, **extra))
        assert proc.returncode != 0 and "Traceback" not in proc.stderr, (extra, proc.stderr)
    assert not bad_max.exists() and not bad_id.exists() and not fake_slurm.log.exists()


@needs_posix
def test_submit_resume_rejects_invalid_run_dirs(tmp_path, fake_slurm):
    # Mutate a valid failed run one way per case; all must exit non-zero without calling sbatch.
    env, w = _submit_env(fake_slurm(401)), atomic_write_json
    cases = {
        "missing_manifest": lambda r: r.manifest_path.unlink(),
        "missing_logs": lambda r: r.logs_dir.rmdir(),
        "missing_checkpoint": lambda r: (r.path / "checkpoint.json").unlink(),
        "corrupt_manifest": lambda r: r.manifest_path.write_text("{"),
        "wrong_run_id": lambda r: w(r.manifest_path, {**r.manifest(), "run_id": "x"}),
        "missing_stage": lambda r: w(r.manifest_path, {**r.manifest(), "stages": {}}),
        "already_done": lambda r: (r.mark("optimize", "done"), w(r.result_path, {})),
        "corrupt_checkpoint": lambda r: (r.path / "checkpoint.json").write_text("{"),
        "invalid_checkpoint": lambda r: w(
            r.path / "checkpoint.json", {**state_mod.initial_checkpoint(r.run_id), "shots": 0}
        ),
    }
    for name, mutate in cases.items():
        run = RunDir.create(tmp_path, ["optimize"], run_id=name)
        w(run.path / "checkpoint.json", state_mod.initial_checkpoint(name))
        run.mark("optimize", "failed", error="stopped")
        mutate(run)
        proc = _run_submit("--resume", str(run.path), env=env)
        assert proc.returncode != 0 and "Traceback" not in proc.stderr, (name, proc.stderr)
    assert not fake_slurm.log.exists()
