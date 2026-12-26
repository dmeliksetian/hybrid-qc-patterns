"""Checkpoint schema, creation, validation, and result builder for Pattern 4."""

import math

STAGE = "optimize"
CHECKPOINT_FILE = "checkpoint.json"
SCHEMA_VERSION = 1
WORKLOAD = "ry-z-v1"
DEFAULT_SHOTS = 256
DEFAULT_SEED = 42
DEFAULT_MAX_ITERATIONS = 12
DEFAULT_STEP_SIZE = 0.4
DEFAULT_INITIAL_THETA = 1.0
CHECKPOINT_KEYS = frozenset(
    {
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
)


def _is_finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_eval_pair(pair, name: str) -> None:
    if (
        not isinstance(pair, dict)
        or set(pair) != {"theta", "energy"}
        or not _is_finite_number(pair["theta"])
        or not _is_finite_number(pair["energy"])
    ):
        raise ValueError(f"checkpoint.json {name} must have finite theta and energy")


def validate_settings(
    *,
    shots: int,
    seed: int,
    max_iterations: int,
    step_size: float,
    next_theta: float,
) -> None:
    """Validate workload settings and parameter value."""
    if type(shots) is not int or shots <= 0:
        raise ValueError("shots must be a positive integer")
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if type(max_iterations) is not int or max_iterations <= 0:
        raise ValueError("max_iterations must be a positive integer")
    if not _is_finite_number(step_size) or step_size <= 0:
        raise ValueError("step_size must be a positive finite number")
    if not _is_finite_number(next_theta):
        raise ValueError("next_theta must be a finite number")


def validate_checkpoint(state: object, expected_run_id: str) -> dict:
    """Validate checkpoint.json schema, run ID, workload settings, and optimizer state."""
    if not isinstance(expected_run_id, str) or not expected_run_id:
        raise ValueError("run_id must be a non-empty string")
    if not isinstance(state, dict) or set(state) != CHECKPOINT_KEYS:
        raise ValueError("checkpoint.json keys do not match expected schema")
    if type(state["schema_version"]) is not int or state["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"checkpoint.json schema_version must be {SCHEMA_VERSION}")
    if state["run_id"] != expected_run_id:
        raise ValueError(f"checkpoint.json run_id does not match {expected_run_id!r}")
    if state["workload"] != WORKLOAD:
        raise ValueError(f"checkpoint.json workload must be {WORKLOAD!r}")
    validate_settings(
        shots=state["shots"],
        seed=state["seed"],
        max_iterations=state["max_iterations"],
        step_size=state["step_size"],
        next_theta=state["next_theta"],
    )

    completed = state["completed_iterations"]
    if type(completed) is not int or not (0 <= completed <= state["max_iterations"]):
        raise ValueError("checkpoint.json completed_iterations is out of range")
    if not isinstance(state["converged"], bool):
        raise ValueError("checkpoint.json converged must be a boolean")

    if completed == 0:
        if state["last"] is not None or state["best"] is not None or state["converged"]:
            raise ValueError(
                "checkpoint.json initial state must have null last/best and converged=false"
            )
    else:
        _validate_eval_pair(state["last"], "last")
        _validate_eval_pair(state["best"], "best")
        if state["best"]["energy"] > state["last"]["energy"]:
            raise ValueError("checkpoint.json best energy cannot exceed last energy")
        if completed == 1 and state["best"] != state["last"]:
            raise ValueError("checkpoint.json best must match last after 1 iteration")
    return state


def initial_checkpoint(
    run_id: str,
    *,
    shots: int = DEFAULT_SHOTS,
    seed: int = DEFAULT_SEED,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    step_size: float = DEFAULT_STEP_SIZE,
    next_theta: float = DEFAULT_INITIAL_THETA,
) -> dict:
    """Create and validate an initial iteration-0 checkpoint.json payload."""
    state = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "workload": WORKLOAD,
        "shots": shots,
        "seed": seed,
        "max_iterations": max_iterations,
        "step_size": step_size,
        "completed_iterations": 0,
        "next_theta": next_theta,
        "last": None,
        "best": None,
        "converged": False,
    }
    return validate_checkpoint(state, run_id)


def build_result(state: dict) -> dict:
    """Build the result.json payload from a finished checkpoint."""
    if state.get("last") is None or state.get("best") is None:
        raise ValueError("checkpoint.json must have non-null last and best to build result")
    return {
        "completed_iterations": state["completed_iterations"],
        "last": state["last"].copy(),
        "best": state["best"].copy(),
    }
