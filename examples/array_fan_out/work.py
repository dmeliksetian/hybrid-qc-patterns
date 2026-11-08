"""Array task: sample a GHZ circuit with this task's own seed and write out/<task>.json.

Run as one task of a Slurm job array (task id from SLURM_ARRAY_TASK_ID), or by hand with
--task. Each task writes only its own files, so tasks never race on shared state.
"""

import argparse
import os

from qiskit import QuantumCircuit
from qiskit.primitives import StatevectorSampler

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

STAGE = "fanout"


def ghz(num_qubits):
    qc = QuantumCircuit(num_qubits)
    qc.h(0)
    for i in range(num_qubits - 1):
        qc.cx(i, i + 1)
    qc.measure_all()
    return qc


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--task", default=os.environ.get("SLURM_ARRAY_TASK_ID"))
    p.add_argument("--num-qubits", type=int, default=4)
    p.add_argument("--shots", type=int, default=256)
    args = p.parse_args(argv)
    if args.task is None:
        p.error("--task is required outside a Slurm job array")
    if not (args.task.isascii() and args.task.isdigit()):
        p.error(f"--task must be a non-negative integer, got {args.task!r}")
    task = int(args.task)

    run = RunDir(args.run_dir)
    with run.stage(STAGE, task=task):  # status goes to tasks/fanout/<task>.json
        sampler = StatevectorSampler(default_shots=args.shots, seed=task)
        result = sampler.run([ghz(args.num_qubits)]).result()[0]
        atomic_write_json(
            run.path / "out" / f"{task}.json",
            {
                "task": task,
                "num_qubits": args.num_qubits,
                "shots": args.shots,
                "counts": result.data.meas.get_counts(),
            },
        )


if __name__ == "__main__":
    main()
