"""Stage 1: sample a GHZ circuit and write the counts to the run directory.

Uses qiskit's built-in StatevectorSampler, so it needs no simulator package and no QPU.
It stands in for the "QPU call" stage; swap the sampler for a hardware-eligible
SamplerV2 (job mode) to run on a real backend.
"""

import argparse
import sys

from qiskit import QuantumCircuit
from qiskit.primitives import StatevectorSampler

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

STAGE = "sample"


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
    p.add_argument("--num-qubits", type=int, default=4)
    p.add_argument("--shots", type=int, default=1024)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--force", action="store_true", help="overwrite existing samples.json")
    args = p.parse_args(argv)

    run = RunDir(args.run_dir)
    if run.samples_path.exists() and not args.force:
        sys.exit(f"{run.samples_path} exists; pass --force to overwrite")

    run.mark(STAGE, "running")
    try:
        sampler = StatevectorSampler(default_shots=args.shots, seed=args.seed)
        pub_result = sampler.run([ghz(args.num_qubits)]).result()[0]
        counts = pub_result.data.meas.get_counts()
        atomic_write_json(
            run.samples_path,
            {"num_qubits": args.num_qubits, "shots": args.shots, "counts": counts},
        )
        record_stage(
            run.provenance_path, STAGE, backend="statevector-sampler", seed=args.seed
        )
    except BaseException as exc:
        run.mark(STAGE, "failed", error=f"{type(exc).__name__}: {exc}")
        raise  # non-zero exit => afterok keeps postprocess from starting
    run.mark(STAGE, "done")


if __name__ == "__main__":
    main()
