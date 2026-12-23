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
from hybrid_patterns.provenance import qpu_account_info, record_stage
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


def _select_qrmi_resource(service: Any) -> Any:
    """
    Select a QRMI resource by QRMI_RESOURCE_ID or the first available resource.
    """
    resources = service.resources()
    if not resources:
        raise ValueError("No quantum resource is available.")
    wanted_id = os.environ.get("QRMI_RESOURCE_ID", "").strip()
    if wanted_id:
        for res in resources:
            if str(res.resource_id()) == wanted_id:
                return res
        raise ValueError(f"Requested QRMI_RESOURCE_ID not found: {wanted_id!r}")
    return resources[0]


def _extract_counts(pub_result: Any) -> dict[str, int]:
    """
    Extract bitstring counts from a Sampler PUB result.
    """
    data_bin = pub_result.data
    if hasattr(data_bin, "meas"):
        raw_counts = data_bin.meas.get_counts()
    elif hasattr(data_bin, "c"):
        raw_counts = data_bin.c.get_counts()
    else:
        first_attr = next(iter(vars(data_bin)))
        raw_counts = getattr(data_bin, first_attr).get_counts()
    return {str(bitstring): int(count) for bitstring, count in raw_counts.items()}


def _sample_with_executor_sampler(
    circuit: Any,
    shots: int,
    *,
    seed: int | None = None,
    attempts: int = 3,
    base_delay: float = 1.0,
    run: RunDir | None = None,
    provenance_base: dict[str, Any] | None = None,
) -> tuple[dict[str, int], str, str | None, dict[str, str | None]]:
    """
    Transpile and run `circuit` on QRMI ExecutorSampler with bounded retry.
    """
    from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
    from qrmi.primitives import QRMIService
    from qrmi.primitives.ibm import ExecutorSampler, get_backend

    from hybrid_patterns.retry import with_backoff

    service = QRMIService()
    resource = _select_qrmi_resource(service)
    backend = get_backend(resource)
    backend_name = str(getattr(backend, "name", resource.resource_id()))
    qpu_info = qpu_account_info(resource)

    isa_circuit = generate_preset_pass_manager(
        optimization_level=1,
        target=backend.target,
        seed_transpiler=seed,
    ).run(circuit)

    sampler = ExecutorSampler(backend, options={"default_shots": shots})

    # Retry submission only (not result()/polling) to avoid double-submitting a QPU job.
    job = with_backoff(
        lambda: sampler.run([isa_circuit]),
        attempts=attempts,
        base_delay=base_delay,
    )
    job_id = str(job.job_id()) if callable(getattr(job, "job_id", None)) else None

    # Record before job.result() so cancelled/timed-out/failed jobs still keep job_id & QPU info.
    if run is not None:
        submitted_extra: dict[str, Any] = {
            **(provenance_base or {}),
            "backend": backend_name,
            "job_id": job_id,
            "service_crn": qpu_info.get("service_crn"),
            "session_id": qpu_info.get("session_id"),
            "job_status": "submitted",
        }
        record_stage(run.provenance_path, STAGE, **submitted_extra)

    pub_result = job.result()[0]
    return _extract_counts(pub_result), backend_name, job_id, qpu_info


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
    run: RunDir | None = None,
    provenance_base: dict[str, Any] | None = None,
) -> tuple[dict[str, int], str, str | None, dict[str, str | None]]:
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
        return counts, "aer", None, {}

    if selected_backend == "ibm-quantum-compute-service":
        circuit = sampling_mod.build_xx_plus_yy_brickwork_circuit(
            num_orbitals=num_orbitals,
            nelec=nelec,
            num_layers=num_layers,
            seed=seed,
        )
        return _sample_with_executor_sampler(circuit, shots=shots, seed=seed, 
                                             run=run, provenance_base=provenance_base)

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

    selected_backend = os.environ.get("HYBRID_BACKEND", "aer").strip() or "aer"
    effective_noise_prob = args.noise_prob if selected_backend == "aer" else None

    with run.stage(STAGE):
        provenance_base: dict[str, Any] = {
            "seed": args.seed,
            "num_orbitals": args.num_orbitals,
            "num_layers": args.num_layers,
            "noise_prob": effective_noise_prob,
            "shots": args.shots,
        }
        counts, backend_name, job_id, qpu_info = sample_siam_counts(
            num_orbitals=args.num_orbitals,
            n_alpha=args.n_alpha,
            n_beta=args.n_beta,
            num_layers=args.num_layers,
            shots=args.shots,
            seed=args.seed,
            two_qubit_depolarizing_prob=args.noise_prob,
            backend=selected_backend,
            run=run,
            provenance_base=provenance_base,
        )
        atomic_write_json(
            run.samples_path,
            {
                "num_orbitals": args.num_orbitals,
                "nelec": [args.n_alpha, args.n_beta],
                "num_layers": args.num_layers,
                "noise_prob": effective_noise_prob,
                "shots": args.shots,
                "backend": backend_name,
                "job_id": job_id,
                "counts": counts,
            },
        )
        provenance_extra: dict[str, Any] = {
            **provenance_base,
            "backend": backend_name,
        }
        if job_id is not None:
            provenance_extra["job_id"] = job_id
        if backend_name != "aer":
            provenance_extra["service_crn"] = qpu_info.get("service_crn")
            provenance_extra["session_id"] = qpu_info.get("session_id")
        record_stage(run.provenance_path, STAGE, **provenance_extra)


if __name__ == "__main__":
    main()