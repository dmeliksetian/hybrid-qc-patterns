"""
Stage 2: read SIAM counts, run SQD post-processing, and write result.json.
"""

from __future__ import annotations

import argparse
import sys
from importlib import util
from pathlib import Path
from typing import Any

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

STAGE = "postprocess"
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


def analyze_sqd(
    samples: dict[str, Any],
    *,
    num_iterations: int = 3,
    samples_per_batch: int = 64,
    num_batches: int = 1,
    max_davidson_cycles: int = 100,
    seed: int | None = 42,
) -> dict[str, Any]:
    """
    Run SQD configuration recovery and SCI on sampled SIAM counts.
    """
    hamiltonian_mod = _load_local_module("pattern01_hamiltonian", "hamiltonian.py")
    sqd_mod = _load_local_module("pattern01_sqd_postprocess", "sqd_postprocess.py")

    num_orbitals = int(samples["num_orbitals"])
    raw_nelec = samples.get("nelec", [num_orbitals // 2, num_orbitals // 2])
    nelec = (int(raw_nelec[0]), int(raw_nelec[1]))
    counts = {str(k): int(v) for k, v in samples["counts"].items()}

    hamiltonian, exact_energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(
        num_orbitals,
        nelec=nelec,
    )
    sqd_result = sqd_mod.run_sqd_postprocess(
        counts,
        hamiltonian,
        num_iterations=num_iterations,
        samples_per_batch=samples_per_batch,
        num_batches=num_batches,
        max_davidson_cycles=max_davidson_cycles,
        seed=seed,
    )
    return {
        "energy": float(sqd_result.energy),
        "exact_energy": float(exact_energy),
        "subspace_dim": int(sqd_result.subspace_dim),
        "num_iterations": int(sqd_result.num_iterations),
        "num_orbitals": num_orbitals,
        "nelec": list(nelec),
    }


def main(argv: list[str] | None = None) -> None:
    """
    Parse CLI arguments, run SQD post-processing, and write `result.json`.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--num-iterations", type=int, default=3)
    parser.add_argument("--samples-per-batch", type=int, default=64)
    parser.add_argument("--num-batches", type=int, default=1)
    parser.add_argument("--max-davidson-cycles", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    with run.stage(STAGE):
        samples_data = read_json(run.samples_path)
        result_payload = analyze_sqd(
            samples_data,
            num_iterations=args.num_iterations,
            samples_per_batch=args.samples_per_batch,
            num_batches=args.num_batches,
            max_davidson_cycles=args.max_davidson_cycles,
            seed=args.seed,
        )
        atomic_write_json(run.result_path, result_payload)
        record_stage(
            run.provenance_path,
            STAGE,
            num_iterations=args.num_iterations,
            num_batches=args.num_batches,
        )


if __name__ == "__main__":
    main()