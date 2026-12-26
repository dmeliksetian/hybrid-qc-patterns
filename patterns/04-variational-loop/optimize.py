"""Run the Pattern 4 variational optimization loop from checkpoint.json."""

import argparse
import math
from pathlib import Path

from qiskit import QuantumCircuit
from qiskit.circuit import Parameter
from qiskit.quantum_info import SparsePauliOp
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
from qiskit_aer import AerSimulator
from qiskit_ibm_runtime.executor_estimator import Estimator
from qiskit_ibm_runtime.fake_provider import FakeManilaV2
from state import CHECKPOINT_FILE, STAGE, build_result, validate_checkpoint

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir


def ry_circuit() -> QuantumCircuit:
    """Return a 1-qubit circuit preparing Ry(theta)|0>."""
    theta = Parameter("theta")
    qc = QuantumCircuit(1)
    qc.ry(theta, 0)
    return qc


def _build_estimator(
    seed: int, shots: int
) -> tuple[QuantumCircuit, SparsePauliOp, Estimator, str]:
    backend = AerSimulator.from_backend(FakeManilaV2())
    pass_manager = generate_preset_pass_manager(backend=backend, seed_transpiler=seed)
    qc = pass_manager.run(ry_circuit())
    observable = SparsePauliOp("Z").apply_layout(qc.layout)
    estimator = Estimator(mode=backend, options={"default_shots": shots})
    return qc, observable, estimator, backend.name


def optimize(run: RunDir) -> dict:
    """Run remaining variational iterations from checkpoint.json and write result.json."""
    checkpoint_path = run.path / CHECKPOINT_FILE
    state = validate_checkpoint(read_json(checkpoint_path), run.run_id)
    seed = state["seed"]
    shots = state["shots"]
    max_iterations = state["max_iterations"]
    step_size = state["step_size"]

    if not state["converged"] and state["completed_iterations"] < max_iterations:
        qc, observable, estimator, backend_name = _build_estimator(seed, shots)
        record_stage(
            run.provenance_path,
            STAGE,
            backend=backend_name,
            seed=seed,
            shots=shots,
        )

        while not state["converged"] and state["completed_iterations"] < max_iterations:
            completed_iterations = state["completed_iterations"]
            # Set per call because the local executor overwrites a seed passed only to
            # AerSimulator.from_backend(...).
            estimator.options.simulator.seed_simulator = seed + completed_iterations

            theta = float(state["next_theta"])
            angles = [theta, theta + math.pi / 2, theta - math.pi / 2]
            evs = estimator.run([(qc, observable, {"theta": angles})]).result()[0].data.evs
            energy, energy_plus, energy_minus = (float(v) for v in evs)

            gradient = 0.5 * (energy_plus - energy_minus)
            next_theta = theta - step_size * gradient

            current = {"theta": theta, "energy": energy}
            state["completed_iterations"] = completed_iterations + 1
            state["next_theta"] = next_theta
            state["last"] = current
            if state["best"] is None or energy < state["best"]["energy"]:
                state["best"] = current.copy()

            atomic_write_json(checkpoint_path, state)

    result = build_result(state)
    atomic_write_json(run.result_path, result)
    return result


def main(argv: list[str] | None = None) -> None:
    """CLI entry point to run or resume the optimization loop inside run.stage."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", required=True)
    args = p.parse_args(argv)

    run = RunDir(Path(args.run_dir).resolve())
    with run.stage(STAGE):
        optimize(run)


if __name__ == "__main__":
    main()
