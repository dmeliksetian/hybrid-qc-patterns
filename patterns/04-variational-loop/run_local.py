"""Create a run directory, write initial checkpoint.json, and run optimize locally."""

import argparse
from pathlib import Path

from optimize import optimize
from state import (
    CHECKPOINT_FILE,
    DEFAULT_INITIAL_THETA,
    DEFAULT_MAX_ITERATIONS,
    DEFAULT_SEED,
    DEFAULT_SHOTS,
    DEFAULT_STEP_SIZE,
    STAGE,
    initial_checkpoint,
    validate_settings,
)

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir


def run_local(
    root: Path,
    *,
    run_id: str | None = None,
    shots: int = DEFAULT_SHOTS,
    seed: int = DEFAULT_SEED,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    step_size: float = DEFAULT_STEP_SIZE,
    next_theta: float = DEFAULT_INITIAL_THETA,
) -> dict:
    """Create a run directory, write initial checkpoint.json, and run optimize locally."""
    if run_id is not None and (
        run_id in ("", ".", "..") or any(c in run_id for c in "/\\\0")
    ):
        raise ValueError(f"invalid run_id: {run_id!r}")
    validate_settings(
        shots=shots,
        seed=seed,
        max_iterations=max_iterations,
        step_size=step_size,
        next_theta=next_theta,
    )
    run = RunDir.create(Path(root).resolve(), [STAGE], run_id=run_id)
    atomic_write_json(
        run.path / CHECKPOINT_FILE,
        initial_checkpoint(
            run.run_id,
            shots=shots,
            seed=seed,
            max_iterations=max_iterations,
            step_size=step_size,
            next_theta=next_theta,
        ),
    )
    print(f"run dir: {run.path}", flush=True)
    with run.stage(STAGE):
        return optimize(run)


def main(argv: list[str] | None = None) -> None:
    """Create a run directory, initialize checkpoint.json, and run optimize.py."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path, help="Parent directory for run directories")
    p.add_argument("--run-id", default=None, help="Optional run directory name")
    p.add_argument("--shots", type=int, default=DEFAULT_SHOTS)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--max-iterations", type=int, default=DEFAULT_MAX_ITERATIONS)
    p.add_argument("--step-size", type=float, default=DEFAULT_STEP_SIZE)
    p.add_argument("--initial-theta", type=float, default=DEFAULT_INITIAL_THETA)
    args = p.parse_args(argv)
    run_local(
        args.root,
        run_id=args.run_id,
        shots=args.shots,
        seed=args.seed,
        max_iterations=args.max_iterations,
        step_size=args.step_size,
        next_theta=args.initial_theta,
    )


if __name__ == "__main__":
    main()
