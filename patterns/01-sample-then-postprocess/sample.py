"""
Stage 1: sample a 6-orbital SIAM brickwork circuit and write counts to the run directory.
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib import util
from pathlib import Path
from typing import Any

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

STAGE = "sample"
HERE = Path(__file__).resolve().parent


def _load_local_module(module_name: str, filename: str) -> Any:
    """
    Load a sibling module from this pattern directory.
    """
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    path = HERE / filename
    spec = util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load {module_name} from {path}")
    module = util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _build_executor_sampler(default_shots: int) -> Any:
    """
    Construct an IBM QRMI ExecutorSampler with `default_shots` set explicitly.
    """
    from qrmi.primitives.ibm import ExecutorSampler  # type: ignore[import-not-found]

    return ExecutorSampler(default_shots=default_shots)


def _sample_with_executor_sampler(
    circuit: Any,
    shots: int,
) -> dict[str, int]:
    """
    Run `circuit` on `ExecutorSampler` (`qrmi.primitives.ibm`) and return counts.
    """
    sampler = _build_executor_sampler(default_shots=shots)
    pub_result = sampler.run([circuit]).result()[0]
    data_bin = pub_result.data
    if hasattr(data_bin, "meas"):
        raw_counts = data_bin.meas.get_counts()
    elif hasattr(data_bin, "c"):
        raw_counts = data_bin.c.get_counts()
    else:
        first_attr = next(iter(vars(data_bin)))
        raw_counts = getattr(data_bin, first_attr).get_counts()
    return {str(bitstring): int(count) for bitstring, count in raw_counts.items()}


def sample_siam_counts(
    *,
    num_orbitals: int = 6,
    n_alpha: int = 3,
    n_beta: int = 3,
    num_layers: int = 2,
    shots: int = 1024,
    seed: int | None = 42,
    two_qubit_depolarizing_prob: float | None = None,
    backend: str | None = None,
) -> tuple[dict[str, int], str]:
    """
    Sample SIAM brickwork circuit counts using `HYBRID_BACKEND` (`aer` by default).
    """
    sampling_mod = _load_local_module("pattern01_sampling", "sampling.py")
    selected_backend = (
        backend
        if backend is not None
        else os.environ.get("HYBRID_BACKEND", "aer").strip() or "aer"
    )
    nelec = (n_alpha, n_beta)

    if selected_backend == "aer":
        counts = sampling_mod.sample_siam_brickwork_counts(
            num_orbitals=num_orbitals,
            nelec=nelec,
            num_layers=num_layers,
            shots=shots,
            seed=seed,
            two_qubit_depolarizing_prob=two_qubit_depolarizing_prob,
            backend="aer",
        )
        return counts, "aer"

    if selected_backend == "ibm-quantum-compute-service":
        circuit = sampling_mod.build_xx_plus_yy_brickwork_circuit(
            num_orbitals=num_orbitals,
            nelec=nelec,
            num_layers=num_layers,
            seed=seed,
        )
        counts = _sample_with_executor_sampler(circuit, shots=shots)
        return counts, "ibm-quantum-compute-service"

    raise ValueError(f"Unsupported HYBRID_BACKEND: {selected_backend!r}")


def main(argv: list[str] | None = None) -> None:
    """
    Parse CLI arguments, sample SIAM counts, and write `samples.json`.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--num-orbitals", type=int, default=6)
    parser.add_argument("--n-alpha", type=int, default=3)
    parser.add_argument("--n-beta", type=int, default=3)
    parser.add_argument("--num-layers", type=int, default=2)
    parser.add_argument("--shots", type=int, default=1024)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--noise-prob", type=float, default=None)
    parser.add_argument(
        "--force", action="store_true", help="overwrite existing samples.json"
    )
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    if run.samples_path.exists() and not args.force:
        sys.exit(f"{run.samples_path} exists; pass --force to overwrite")

    with run.stage(STAGE):
        counts, backend_name = sample_siam_counts(
            num_orbitals=args.num_orbitals,
            n_alpha=args.n_alpha,
            n_beta=args.n_beta,
            num_layers=args.num_layers,
            shots=args.shots,
            seed=args.seed,
            two_qubit_depolarizing_prob=args.noise_prob,
        )
        atomic_write_json(
            run.samples_path,
            {
                "num_orbitals": args.num_orbitals,
                "nelec": [args.n_alpha, args.n_beta],
                "num_layers": args.num_layers,
                "shots": args.shots,
                "backend": backend_name,
                "counts": counts,
            },
        )
        record_stage(
            run.provenance_path,
            STAGE,
            backend=backend_name,
            seed=args.seed,
            num_orbitals=args.num_orbitals,
            shots=args.shots,
        )


if __name__ == "__main__":
    main()