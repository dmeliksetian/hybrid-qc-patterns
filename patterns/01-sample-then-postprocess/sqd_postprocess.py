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


def _occupancies_from_sci_state(
    sci_state: Any,
    norb: int,
) -> tuple[np.ndarray, np.ndarray] | None:
    """
    Compute `(occ_alpha, occ_beta)` from `SCIState.amplitudes` if present.
    """
    amplitudes = getattr(sci_state, "amplitudes", None)
    if amplitudes is None:
        return None

    amp = np.asarray(amplitudes, dtype=np.float64)
    if amp.ndim != 2 or amp.shape[0] < norb or amp.shape[1] < norb:
        return None

    weights = np.abs(amp) ** 2
    total_w = float(np.sum(weights))
    if total_w > 0.0:
        weights = weights / total_w

    # Alpha occupancy sums over beta axis (axis=1); beta sums over alpha axis (axis=0).
    occ_a = np.clip(np.sum(weights[:norb, :], axis=1), 0.0, 1.0)
    occ_b = np.clip(np.sum(weights[:, :norb], axis=0), 0.0, 1.0)
    return occ_a, occ_b


def _extract_sci_energy_and_occupancies(
    sci_result: Any,
    norb: int,
    nelec: tuple[int, int],
) -> tuple[float, tuple[np.ndarray, np.ndarray] | None]:
    """
    Return `(lowest_energy, (occ_alpha, occ_beta) | None)` from `sci_result`.
    """
    _ = nelec
    if isinstance(sci_result, list):
        if not sci_result:
            raise RuntimeError("solve_sci_batch returned an empty list")
        item = sci_result[0]
    else:
        item = sci_result

    if isinstance(item, tuple):
        energies = np.asarray(item[0], dtype=np.float64).reshape(-1)
        if energies.size == 0:
            raise RuntimeError("solve_sci_batch returned no energies")
        return float(np.min(energies)), None

    raw_energy = getattr(item, "energy", None)
    if raw_energy is not None:
        occ = _occupancies_from_sci_state(getattr(item, "sci_state", None), norb)
        return float(np.asarray(raw_energy, dtype=np.float64).reshape(-1)[0]), occ

    raw_energies = getattr(item, "sci_energies", None)
    if raw_energies is None:
        raw_energies = getattr(item, "energies", None)
    if raw_energies is None and isinstance(item, dict):
        raw_energies = item.get("energy", item.get("sci_energies", item.get("energies")))
    if raw_energies is None:
        raise RuntimeError(
            f"Unable to extract energies from SCI result of type {type(item).__name__}"
        )

    energies = np.asarray(raw_energies, dtype=np.float64).reshape(-1)
    if energies.size == 0:
        raise RuntimeError("solve_sci_batch returned no energies")
    return float(np.min(energies)), None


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
    to iteratively refine orbital occupancies and diagonalize in the selected
    CI subspace. Returns `SQDResult` containing the energy estimate, subspace
    dimension, and completed iteration count.
    """
    if num_iterations < 1:
        raise ValueError("num_iterations must be >= 1")
    if samples_per_batch < 1 or num_batches < 1:
        raise ValueError("samples_per_batch and num_batches must be >= 1")

    ham_mod = _load_hamiltonian_module()
    norb = int(hamiltonian.num_orbitals)
    n_alpha, n_beta = ham_mod._validate_nelec(hamiltonian.nelec, norb)
    num_qubits = int(hamiltonian.num_qubits)

    cleaned_counts = _validate_counts(counts, num_qubits)
    bitstring_array, prob_array = counts_to_arrays(cleaned_counts)
    current_bitstrings = np.asarray(bitstring_array)
    current_probs = np.asarray(prob_array, dtype=np.float64).reshape(-1)

    if current_bitstrings.ndim != 2 or current_bitstrings.shape[0] == 0:
        raise ValueError("counts_to_arrays returned no bitstrings")

    prob_sum = float(np.sum(current_probs))
    current_probs = (
        current_probs / prob_sum
        if prob_sum > 0.0
        else np.full(
            current_bitstrings.shape[0],
            1.0 / current_bitstrings.shape[0],
            dtype=np.float64,
        )
    )

    occupancies_alpha = np.full(norb, n_alpha / max(1, norb), dtype=np.float64)
    occupancies_beta = np.full(norb, n_beta / max(1, norb), dtype=np.float64)

    rng = np.random.default_rng(seed)
    best_energy = float("inf")
    final_subspace_dim = 0
    completed_iters = 0

    for iteration in range(num_iterations):
        completed_iters = iteration + 1
        if iteration > 0:
            rand_seed = None if seed is None else int(rng.integers(0, 2**31 - 1))
            recovered_bs, recovered_probs = recover_configurations(
                current_bitstrings,
                current_probs,
                (occupancies_alpha, occupancies_beta),
                n_alpha,
                n_beta,
                rand_seed=rand_seed,
            )
            recovered_bs = np.asarray(recovered_bs)
            if recovered_bs.ndim == 2 and recovered_bs.shape[0] > 0:
                current_bitstrings = np.vstack([current_bitstrings, recovered_bs])
                rec_probs = np.asarray(recovered_probs, dtype=np.float64).reshape(-1)
                if rec_probs.size == recovered_bs.shape[0]:
                    current_probs = np.concatenate([current_probs, rec_probs])
                else:
                    current_probs = np.full(
                        current_bitstrings.shape[0],
                        1.0 / current_bitstrings.shape[0],
                        dtype=np.float64,
                    )
                total = float(np.sum(current_probs))
                if total > 0.0:
                    current_probs = current_probs / total

        post_bs, post_probs = postselect_by_hamming_right_and_left(
            current_bitstrings,
            current_probs,
            hamming_right=n_alpha,
            hamming_left=n_beta,
        )
        post_bs = np.asarray(post_bs)
        post_probs = np.asarray(post_probs, dtype=np.float64).reshape(-1)
        if post_bs.ndim !=  2 or post_bs.shape[0] == 0:
            batch = current_bitstrings[:1]
        else:
            post_sum = float(np.sum(post_probs))
            norm_probs = (
                post_probs / post_sum
                if post_sum > 0.0
                else np.full(
                    post_bs.shape[0],
                    1.0 / post_bs.shape[0],
                    dtype=np.float64,
                )
            )
            batches = subsample(
                post_bs,
                norm_probs,
                samples_per_batch=min(samples_per_batch, post_bs.shape[0]),
                num_batches=num_batches,
                rand_seed=rng,
            )
            batch = np.asarray(batches[0]) if batches else post_bs[:1]

        ci_strs = bitstring_matrix_to_ci_strs(batch, norb)
        final_subspace_dim = _subspace_dimension(ci_strs)

        sci_results = solve_sci_batch(
            [ci_strs],
            hamiltonian.h1e,
            hamiltonian.h2e,
            norb,
            (n_alpha, n_beta),
            max_cycle=max_davidson_cycles,
        )
        if not sci_results:
            raise RuntimeError("solve_sci_batch returned no results")

        top_result = sci_results[0]
        energy = float(top_result.energy)
        if energy < best_energy:
            best_energy = energy

        updated_occ = _occupancies_from_sci_state(
            getattr(top_result, "sci_state", None),
            norb,
        )
        if updated_occ is not None:
            occupancies_alpha, occupancies_beta = updated_occ

    return SQDResult(
        energy=best_energy,
        subspace_dim=final_subspace_dim,
        num_iterations=completed_iters,
    )