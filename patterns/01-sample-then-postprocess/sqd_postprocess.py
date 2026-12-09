"""
SQD configuration recovery and SCI subspace diagonalization for SIAM.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from importlib import util
from pathlib import Path
from typing import Any

import numpy as np
from qiskit_addon_sqd.counts import counts_to_arrays
from qiskit_addon_sqd.fermion import (
    bitstring_matrix_to_ci_strs,
    recover_configurations,
    solve_sci_batch,
)
from qiskit_addon_sqd.subsampling import postselect_by_hamming_right_and_left, subsample


@dataclass(frozen=True)
class SQDResult:
    """
    Result returned by SQD configuration recovery and SCI diagonalization.
    """

    energy: float
    subspace_dim: int
    num_iterations: int


def _load_hamiltonian_module() -> Any:
    """
    Return the `hamiltonian` module from `patterns/01-sample-then-postprocess`.
    """
    module_name = "pattern01_hamiltonian"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing

    src = Path(__file__).resolve().with_name("hamiltonian.py")
    spec = util.spec_from_file_location(module_name, src)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load hamiltonian module from {src}")
    module = util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _validate_counts(counts: dict[str, int], num_qubits: int) -> dict[str, int]:
    """
    Validate non-empty counts with valid bitstrings for `num_qubits`.
    """
    if not counts:
        raise ValueError("counts must not be empty")

    cleaned: dict[str, int] = {}
    total_shots = 0
    for raw_bits, raw_count in counts.items():
        count = int(raw_count)
        if count < 0:
            raise ValueError(f"Negative shot count {count} for bitstring {raw_bits!r}")
        bits = str(raw_bits).strip()
        if len(bits) != num_qubits or any(ch not in ("0", "1") for ch in bits):
            raise ValueError(
                f"Invalid bitstring {raw_bits!r} for {num_qubits} qubits"
            )
        if count > 0:
            cleaned[bits] = cleaned.get(bits, 0) + count
            total_shots += count

    if total_shots == 0 or not cleaned:
        raise ValueError("counts must contain at least one positive shot count")
    return cleaned


def _subspace_dimension(ci_strs: tuple[np.ndarray, np.ndarray]) -> int:
    """
    Return CI subspace dimension from `(alpha_ci_strs, beta_ci_strs)`.
    """
    alpha_ci, beta_ci = ci_strs
    return int(len(alpha_ci)) * int(len(beta_ci))


def _unpack_orbital_occupancies(
    sci_result: Any,
    norb: int,
) -> tuple[np.ndarray, np.ndarray] | None:
    """
    Extract `(occ_alpha, occ_beta)` from `SCIResult.orbital_occupancies`.
    """
    raw_occ = getattr(sci_result, "orbital_occupancies", None)
    if raw_occ is None:
        return None

    if isinstance(raw_occ, tuple) and len(raw_occ) == 2:
        occ_a = np.asarray(raw_occ[0], dtype=np.float64).reshape(-1)[:norb]
        occ_b = np.asarray(raw_occ[1], dtype=np.float64).reshape(-1)[:norb]
        if occ_a.size == norb and occ_b.size == norb:
            return np.clip(occ_a, 0.0, 1.0), np.clip(occ_b, 0.0, 1.0)
        return None

    occ_arr = np.asarray(raw_occ, dtype=np.float64)
    if occ_arr.ndim == 2 and occ_arr.shape[0] >= 2 and occ_arr.shape[1] >= norb:
        return (
            np.clip(occ_arr[0, :norb], 0.0, 1.0),
            np.clip(occ_arr[1, :norb], 0.0, 1.0),
        )
    return None


def _normalize_probs(probs: np.ndarray, size: int) -> np.ndarray:
    """
    Normalize a probability vector of length `size`, falling back to uniform.
    """
    arr = np.asarray(probs, dtype=np.float64).reshape(-1)
    if arr.size != size:
        return np.full(size, 1.0 / size, dtype=np.float64)
    total = float(np.sum(arr))
    if total > 0.0:
        return arr / total
    return np.full(size, 1.0 / size, dtype=np.float64)


def run_sqd_postprocess(
    counts: dict[str, int],
    hamiltonian: Any,
    *,
    num_iterations: int = 3,
    samples_per_batch: int = 64,
    num_batches: int = 1,
    max_davidson_cycles: int = 100,
    seed: int | None = 42,
) -> SQDResult:
    """
    Recover configurations from `counts` and run SQD SCI on `hamiltonian`.

    Uses `qiskit-addon-sqd` with its default SCI solver (`solve_sci_batch`)
    to iteratively refine orbital occupancies and diagonalize across subsampled
    CI subspace. Returns `SQDResult` with the lowest energy estimate, subspace
    dimension of the best-energy batch, and completed iteration count.
    """
    if num_iterations < 1:
        raise ValueError("num_iterations must be >= 1")
    if samples_per_batch < 1 or num_batches < 1:
        raise ValueError("samples_per_batch and num_batches must be >= 1")

    ham_mod = _load_hamiltonian_module()
    norb = int(hamiltonian.num_orbitals)
    n_alpha, n_beta = ham_mod.validate_nelec(hamiltonian.nelec, norb)
    num_qubits = int(hamiltonian.num_qubits)

    cleaned_counts = _validate_counts(counts, num_qubits)
    bitstring_array, prob_array = counts_to_arrays(cleaned_counts)
    raw_bitstrings = np.asarray(bitstring_array)
    if raw_bitstrings.ndim != 2 or raw_bitstrings.shape[0] == 0:
        raise ValueError("counts_to_arrays returned no bitstrings")
    raw_probs = _normalize_probs(prob_array, raw_bitstrings.shape[0])

    occupancies_alpha = np.full(norb, n_alpha / max(1, norb), dtype=np.float64)
    occupancies_beta = np.full(norb, n_beta / max(1, norb), dtype=np.float64)

    rng = np.random.default_rng(seed)
    best_energy = float("inf")
    best_subspace_dim = 0
    completed_iters = 0

    for iteration in range(num_iterations):
        completed_iters = iteration + 1

        if iteration == 0:
            candidate_bs = raw_bitstrings
            candidate_probs = raw_probs
        else:
            rand_seed = None if seed is None else int(rng.integers(0, 2**31 - 1))
            recovered_bs, recovered_probs = recover_configurations(
                raw_bitstrings,
                raw_probs,
                (occupancies_alpha, occupancies_beta),
                n_alpha,
                n_beta,
                rand_seed=rand_seed,
            )
            recovered_bs = np.asarray(recovered_bs)
            if recovered_bs.ndim == 2 and recovered_bs.shape[0] > 0:
                candidate_bs = np.vstack([raw_bitstrings, recovered_bs])
                rec_probs = np.asarray(recovered_probs, dtype=np.float64).reshape(-1)
                if rec_probs.size == recovered_bs.shape[0]:
                    combined = np.concatenate([raw_probs, rec_probs])
                else:
                    combined = np.full(
                        candidate_bs.shape[0],
                        1.0 / candidate_bs.shape[0],
                        dtype=np.float64,
                    )
                candidate_probs = _normalize_probs(combined, candidate_bs.shape[0])
            else:
                candidate_bs = raw_bitstrings
                candidate_probs = raw_probs
                
        post_bs, post_probs = postselect_by_hamming_right_and_left(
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
        pool_probs = _normalize_probs(post_probs, post_bs.shape[0])

        sub_seed = None if seed is None else int(rng.integers(0, 2**31 - 1))
        batches = subsample(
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
        if not batch_arrays:
            raise RuntimeError("subsample returned no non-empty batches")

        ci_strs_list = [bitstring_matrix_to_ci_strs(b, norb) for b in batch_arrays]
        subspace_dims = [_subspace_dimension(ci) for ci in ci_strs_list]

        sci_results = solve_sci_batch(
            ci_strs_list,
            hamiltonian.h1e,
            hamiltonian.h2e,
            norb,
            (n_alpha, n_beta),
            max_cycle=max_davidson_cycles,
        )
        if not sci_results:
            raise RuntimeError("solve_sci_batch returned no results")

        iter_best_energy = float("inf")
        iter_best_occ: tuple[np.ndarray, np.ndarray] | None = None
        for res, sub_dim in zip(sci_results, subspace_dims):
            energy = float(res.energy)
            if energy < iter_best_energy:
                iter_best_energy = energy
                iter_best_occ = _unpack_orbital_occupancies(res, norb)
            if energy < best_energy:
                best_energy = energy
                best_subspace_dim = sub_dim

        if iter_best_occ is not None:
            occupancies_alpha, occupancies_beta = iter_best_occ

    return SQDResult(
        energy=best_energy,
        subspace_dim=best_subspace_dim,
        num_iterations=completed_iters,
    )