"""Array task: estimate the objective for one chunk of the QAOA sweep in grid.json.

Run as one task of a Slurm job array (task id from SLURM_ARRAY_TASK_ID), or by hand with
--task. Each task writes only its own files, so tasks never race on shared state.
"""

import argparse
import os

from qiskit import QuantumCircuit
from qiskit.circuit import Parameter
from qiskit.quantum_info import SparsePauliOp
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
from qiskit_aer import AerSimulator
from qiskit_ibm_runtime.executor_estimator import Estimator
from qiskit_ibm_runtime.fake_provider import FakeManilaV2

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.provenance import record_task_provenance
from hybrid_patterns.rundir import RunDir

STAGE = "chunk"


def qaoa_max_cut() -> QuantumCircuit:
    """Return a single-layer QAOA circuit with symbolic gamma and beta."""
    gamma = Parameter("gamma")
    beta = Parameter("beta")
    qc = QuantumCircuit(2)
    qc.h([0, 1])
    # Evolve under the cut objective (I - Z0 Z1) / 2, up to global phase.
    qc.rzz(-gamma, 0, 1)
    qc.rx(2 * beta, [0, 1])
    return qc


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--task", default=os.environ.get("SLURM_ARRAY_TASK_ID"))
    p.add_argument("--shots", type=int, default=256)
    args = p.parse_args(argv)
    if args.task is None:
        p.error("--task is required outside a Slurm job array")
    if not (args.task.isascii() and args.task.isdigit()):
        p.error(f"--task must be a non-negative integer, got {args.task!r}")
    if args.shots <= 0:
        p.error("--shots must be a positive integer")
    task = int(args.task)

    run = RunDir(args.run_dir)
    with run.stage(STAGE, task=task):  # status goes to tasks/chunk/<task>.json
        # Clear any prior tasks/chunk/<task>.provenance.json on retry so a stale
        # record cannot survive if this attempt exits early.
        run.task_path(STAGE, task).with_suffix(".provenance.json").unlink(missing_ok=True)
        try:
            grid = read_json(run.path / "grid.json")
            chunk_size = grid["chunk_size"]

            if type(chunk_size) is not int or chunk_size <= 0:
                raise ValueError("grid.json chunk_size must be a positive integer")

            start = task * chunk_size
            points = grid["points"][start : start + chunk_size]

            if not points:
                raise ValueError(f"grid.json has no points for task {task}")

            backend = AerSimulator.from_backend(FakeManilaV2(), seed_simulator=42)
            pass_manager = generate_preset_pass_manager(backend=backend, seed_transpiler=42)

            qc = pass_manager.run(qaoa_max_cut())

            # Minimize the negative expected cut, (ZZ - II) / 2.
            objective = SparsePauliOp.from_list([("ZZ", 0.5), ("II", -0.5)])
            objective = objective.apply_layout(qc.layout)

            # Grid points are stored in gamma, beta order.
            parameter_values = {("gamma", "beta"): points}
            estimator = Estimator(mode=backend, options={"default_shots": args.shots})
            objectives = estimator.run([(qc, objective, parameter_values)]).result()[0].data.evs

            atomic_write_json(
                run.path / "out" / f"{task}.json",
                {
                    "task": task,
                    "shots": args.shots,
                    "points": [
                        {"gamma": gamma, "beta": beta, "objective": float(value)}
                        for (gamma, beta), value in zip(points, objectives, strict=True)
                    ],
                },
            )
            record_task_provenance(
                run.provenance_path,
                STAGE,
                task,
                status="done",
                backend=backend.name,
                shots=args.shots,
            )
        except BaseException as exc:
            record_task_provenance(
                run.provenance_path,
                STAGE,
                task,
                status="failed",
                error_message=type(exc).__name__,
            )
            raise


if __name__ == "__main__":
    main()
