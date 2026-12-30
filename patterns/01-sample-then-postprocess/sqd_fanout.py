"""
Fan-out SQD execution helpers for Pattern 1 (prepare, batch array, reduce).
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib import util
from pathlib import Path
from typing import Any

import numpy as np

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.provenance import record_task_provenance
from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent
DEFAULT_SQD_SEED = 42
SQD_CONFIG_FILENAME = "sqd_config.json"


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


def fanout_stage_names(num_iterations: int) -> list[str]:
    """
    Return per-iteration manifest stage names for fan-out mode.
    """
    if num_iterations < 1:
        raise ValueError("num_iterations must be >= 1")
    stages: list[str] = []
    for k in range(1, num_iterations + 1):
        if k == 1:
            stages.append("iter-1-prepare")
        stages.append(f"iter-{k}-batch")
        stages.append(f"iter-{k}-reduce")
    return stages


def sqd_config_path(run: RunDir) -> Path:
    """
    Return the path to `sqd_config.json` inside `run`.
    """
    return run.path / SQD_CONFIG_FILENAME


def write_sqd_config(
    run: RunDir,
    *,
    num_iterations: int = 3,
    num_batches: int = 1,
    samples_per_batch: int = 64,
    max_davidson_cycles: int = 100,
    sqd_seed: int = DEFAULT_SQD_SEED,
) -> Path:
    """
    Persist SQD fan-out settings (excluding num_orbitals and nelec).
    """
    path = sqd_config_path(run)
    atomic_write_json(
        path,
        {
            "num_iterations": int(num_iterations),
            "num_batches": int(num_batches),
            "samples_per_batch": int(samples_per_batch),
            "max_davidson_cycles": int(max_davidson_cycles),
            "sqd_seed": int(sqd_seed),
        },
    )
    return path


def load_sqd_config(run: RunDir) -> dict[str, int]:
    """
    Load `sqd_config.json` with defaults matching `postprocess.py`.
    """
    path = sqd_config_path(run)
    if not path.exists():
        return {
            "num_iterations": 3,
            "num_batches": 1,
            "samples_per_batch": 64,
            "max_davidson_cycles": 100,
            "sqd_seed": DEFAULT_SQD_SEED,
        }
    raw = read_json(path)
    return {
        "num_iterations": int(raw.get("num_iterations", 3)),
        "num_batches": int(raw.get("num_batches", 1)),
        "samples_per_batch": int(raw.get("samples_per_batch", 64)),
        "max_davidson_cycles": int(raw.get("max_davidson_cycles", 100)),
        "sqd_seed": int(raw.get("sqd_seed", DEFAULT_SQD_SEED)),
    }


def _batch_input_path(run: RunDir, iteration: int, batch_idx: int) -> Path:
    return run.path / "batches" / str(iteration) / f"{batch_idx}.npz"


def _batch_output_path(run: RunDir, iteration: int, batch_idx: int) -> Path:
    return run.path / "out" / str(iteration) / f"{batch_idx}.json"


def _reduce_state_path(run: RunDir, iteration: int) -> Path:
    return run.path / "state" / f"iter-{iteration}-reduce.json"


def _atomic_write_npz(path: Path, arrays: dict[str, np.ndarray]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    with open(tmp, "wb") as fh:
        np.savez(fh, **arrays)
    os.replace(tmp, path)


def _draw_seeds_for_iteration(
    iteration: int,
    sqd_seed: int | None,
) -> tuple[int | None, int | None]:
    """
    Return `(recover_seed, subsample_seed)` matching `run_sqd_postprocess` RNG draws.
    """
    if sqd_seed is None:
        return None, None
    rng = np.random.default_rng(sqd_seed)
    if iteration == 1:
        sub_seed = int(rng.integers(0, 2**31 - 1))
        return None, sub_seed
    skip_draws = 2 * iteration - 3
    for _ in range(skip_draws):
        rng.integers(0, 2**31 - 1)
    recover_seed = int(rng.integers(0, 2**31 - 1))
    sub_seed = int(rng.integers(0, 2**31 - 1))
    return recover_seed, sub_seed


def prepare_iteration(run: RunDir, iteration: int) -> list[Path]:
    """
    Prepare and atomically write `batches/<iteration>/<b>.npz` for all batches.
    """
    if iteration < 1:
        raise ValueError("iteration must be >= 1")
    cfg = load_sqd_config(run)
    num_batches = cfg["num_batches"]
    samples_per_batch = cfg["samples_per_batch"]
    sqd_seed = cfg["sqd_seed"]

    samples = read_json(run.samples_path)
    ham_mod = _load_local_module("pattern01_hamiltonian", "hamiltonian.py")
    sqd_mod = _load_local_module("pattern01_sqd_postprocess", "sqd_postprocess.py")

    norb = int(samples["num_orbitals"])
    raw_nelec = samples.get("nelec", [norb // 2, norb // 2])
    n_alpha, n_beta = ham_mod.validate_nelec(
        (int(raw_nelec[0]), int(raw_nelec[1])), norb
    )
    num_qubits = int(samples.get("num_qubits", 2 * norb))
    cleaned_counts = sqd_mod._validate_counts(samples["counts"], num_qubits)
    bitstring_array, prob_array = sqd_mod.counts_to_arrays(cleaned_counts)
    raw_bitstrings = np.asarray(bitstring_array)
    raw_probs = sqd_mod._normalize_probs(prob_array, raw_bitstrings.shape[0])

    recover_seed, sub_seed = _draw_seeds_for_iteration(iteration, sqd_seed)

    if iteration == 1:
        candidate_bs = raw_bitstrings
        candidate_probs = raw_probs
    else:
        prev_state = read_json(_reduce_state_path(run, iteration - 1))
        occ_a = np.asarray(prev_state["occupancies_alpha"], dtype=np.float64)
        occ_b = np.asarray(prev_state["occupancies_beta"], dtype=np.float64)
        recovered_bs, recovered_probs = sqd_mod.recover_configurations(
            raw_bitstrings,
            raw_probs,
            (occ_a, occ_b),
            n_alpha,
            n_beta,
            rand_seed=recover_seed,
        )
        recovered_bs = np.asarray(recovered_bs)
        if recovered_bs.ndim == 2 and recovered_bs.shape[0] > 0:
            candidate_bs = recovered_bs
            candidate_probs = sqd_mod._normalize_probs(
                recovered_probs, candidate_bs.shape[0]
            )
        else:
            candidate_bs = raw_bitstrings
            candidate_probs = raw_probs

    post_bs, post_probs = sqd_mod.postselect_by_hamming_right_and_left(
        candidate_bs,
        candidate_probs,
        hamming_right=n_alpha,
        hamming_left=n_beta,
    )
    post_bs = np.asarray(post_bs)
    if post_bs.ndim != 2 or post_bs.shape[0] == 0:
        raise ValueError(
            f"No bitstrings matched target Hamming weights {(n_alpha, n_beta)}"
        )
    pool_probs = sqd_mod._normalize_probs(post_probs, post_bs.shape[0])

    batches = sqd_mod.subsample(
        post_bs,
        pool_probs,
        samples_per_batch=min(samples_per_batch, post_bs.shape[0]),
        num_batches=num_batches,
        rand_seed=sub_seed,
    )
    batch_arrays = [
        np.asarray(b)
        for b in batches
        if np.asarray(b).ndim == 2 and np.asarray(b).shape[0] > 0
    ]
    if len(batch_arrays) != num_batches:
        raise RuntimeError(
            f"Expected {num_batches} non-empty batches, got {len(batch_arrays)}"
        )

    written: list[Path] = []
    for batch_idx, batch_mat in enumerate(batch_arrays):
        out_path = _batch_input_path(run, iteration, batch_idx)
        _atomic_write_npz(out_path, {"batch": batch_mat})
        written.append(out_path)
    return written


def run_batch_task(run: RunDir, iteration: int, batch_idx: int) -> Path:
    """
    Solve one pre-prepared batch, write `out/<iter>/<b>.json`, and record provenance.
    """
    stage = f"iter-{iteration}-batch"
    cfg = load_sqd_config(run)
    samples = read_json(run.samples_path)
    ham_mod = _load_local_module("pattern01_hamiltonian", "hamiltonian.py")
    sqd_mod = _load_local_module("pattern01_sqd_postprocess", "sqd_postprocess.py")

    norb = int(samples["num_orbitals"])
    raw_nelec = samples.get("nelec", [norb // 2, norb // 2])
    nelec = ham_mod.validate_nelec((int(raw_nelec[0]), int(raw_nelec[1])), norb)
    hamiltonian, _ = ham_mod.get_siam_hamiltonian_and_energy(norb, nelec=nelec)

    with run.stage(stage, task=batch_idx):
        npz_path = _batch_input_path(run, iteration, batch_idx)
        with np.load(npz_path) as data:
            batch_mat = np.asarray(data["batch"])
        ci_strs = sqd_mod.bitstring_matrix_to_ci_strs(batch_mat, norb)
        subspace_dim = sqd_mod._subspace_dimension(ci_strs)
        sci_results = sqd_mod.solve_sci_batch(
            [ci_strs],
            hamiltonian.h1e,
            hamiltonian.h2e,
            norb,
            nelec,
            max_cycle=cfg["max_davidson_cycles"],
        )
        if not sci_results:
            raise RuntimeError("solve_sci_batch returned no results")
        res = sci_results[0]
        unpacked = sqd_mod._unpack_orbital_occupancies(res, norb)
        if unpacked is None:
            occ_a = np.full(norb, nelec[0] / max(1, norb), dtype=np.float64)
            occ_b = np.full(norb, nelec[1] / max(1, norb), dtype=np.float64)
        else:
            occ_a, occ_b = unpacked

        out_path = _batch_output_path(run, iteration, batch_idx)
        atomic_write_json(
            out_path,
            {
                "energy": float(res.energy),
                "subspace_dim": int(subspace_dim),
                "occupancies_alpha": occ_a.tolist(),
                "occupancies_beta": occ_b.tolist(),
            },
        )
        record_task_provenance(
            run.provenance_path,
            stage,
            batch_idx,
            iteration=iteration,
            batch_index=batch_idx,
            subspace_dim=int(subspace_dim),
        )
    return out_path


def reduce_iteration(run: RunDir, iteration: int) -> None:
    """
    Summarize batch tasks, validate outputs, update state, and write results.

    Calls `run.summarize` on the batch stage before reading `out/` or writing
    state or `result.json` so failed arrays never leave partial outputs.
    """
    cfg = load_sqd_config(run)
    num_iterations = cfg["num_iterations"]
    num_batches = cfg["num_batches"]
    batch_stage = f"iter-{iteration}-batch"
    reduce_stage = f"iter-{iteration}-reduce"

    with run.stage(reduce_stage):
        # Must run first before reading out/ or writing any state/result.json.
        run.summarize(batch_stage, num_batches)

        batch_records: list[dict[str, Any]] = []
        for batch_idx in range(num_batches):
            out_path = _batch_output_path(run, iteration, batch_idx)
            if not out_path.exists():
                raise FileNotFoundError(f"Missing batch output: {out_path}")
            payload = read_json(out_path)
            if "energy" not in payload or "subspace_dim" not in payload:
                raise ValueError(f"Invalid batch output schema in {out_path}")
            batch_records.append(payload)

        prev_best_energy = float("inf")
        prev_best_subspace_dim = 0
        if iteration > 1:
            prev_state = read_json(_reduce_state_path(run, iteration - 1))
            prev_best_energy = float(prev_state["best_energy"])
            prev_best_subspace_dim = int(prev_state["best_subspace_dim"])

        iter_best = min(batch_records, key=lambda rec: float(rec["energy"]))
        iter_best_energy = float(iter_best["energy"])
        if iter_best_energy < prev_best_energy:
            best_energy = iter_best_energy
            best_subspace_dim = int(iter_best["subspace_dim"])
        else:
            best_energy = prev_best_energy
            best_subspace_dim = prev_best_subspace_dim

        state_payload = {
            "iteration": iteration,
            "best_energy": best_energy,
            "best_subspace_dim": best_subspace_dim,
            "iter_best_energy": iter_best_energy,
            "occupancies_alpha": iter_best.get("occupancies_alpha", []),
            "occupancies_beta": iter_best.get("occupancies_beta", []),
        }
        atomic_write_json(_reduce_state_path(run, iteration), state_payload)

        if iteration < num_iterations:
            prepare_iteration(run, iteration + 1)
        else:
            samples = read_json(run.samples_path)
            ham_mod = _load_local_module("pattern01_hamiltonian", "hamiltonian.py")
            norb = int(samples["num_orbitals"])
            raw_nelec = samples.get("nelec", [norb // 2, norb // 2])
            nelec = (int(raw_nelec[0]), int(raw_nelec[1]))
            _, exact_energy = ham_mod.get_siam_hamiltonian_and_energy(norb, nelec=nelec)
            atomic_write_json(
                run.result_path,
                {
                    "energy": float(best_energy),
                    "exact_energy": float(exact_energy),
                    "subspace_dim": int(best_subspace_dim),
                    "num_iterations": int(num_iterations),
                    "num_orbitals": norb,
                    "nelec": list(nelec),
                },
            )


def main(argv: list[str] | None = None) -> None:
    """
    CLI entrypoint for `prepare`, `batch`, and `reduce` fan-out steps.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--mode", choices=["prepare", "batch", "reduce"], required=True)
    parser.add_argument("--iteration", type=int, required=True)
    parser.add_argument("--batch-index", type=int, default=None)
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    if args.mode == "prepare":
        with run.stage(f"iter-{args.iteration}-prepare"):
            prepare_iteration(run, args.iteration)
    elif args.mode == "batch":
        task_id = args.batch_index
        if task_id is None:
            env_task = os.environ.get("SLURM_ARRAY_TASK_ID", "").strip()
            if not env_task:
                raise ValueError("--batch-index or SLURM_ARRAY_TASK_ID is required")
            task_id = int(env_task)
        run_batch_task(run, args.iteration, task_id)
    elif args.mode == "reduce":
        reduce_iteration(run, args.iteration)


if __name__ == "__main__":
    main()