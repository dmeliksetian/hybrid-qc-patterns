"""
Unit tests for SQD configuration recovery and SCI subspace diagonalization.
"""

import sys
from importlib import util
from pathlib import Path

import numpy as np
import pytest
from qiskit_addon_sqd.counts import counts_to_arrays
from qiskit_addon_sqd.fermion import (
    bitstring_matrix_to_ci_strs,
    recover_configurations,
    solve_sci_batch,
)
from qiskit_addon_sqd.subsampling import postselect_by_hamming_right_and_left

SRC = Path(__file__).resolve().parents[3] / "patterns" / "01-sample-then-postprocess"


def _load_module(name: str, path: Path):
    spec = util.spec_from_file_location(name, path)
    mod = util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


hamiltonian_mod = _load_module("pattern01_hamiltonian", SRC / "hamiltonian.py")
sampling_mod = _load_module("pattern01_sampling", SRC / "sampling.py")
sqd_mod = _load_module("pattern01_sqd_postprocess", SRC / "sqd_postprocess.py")


def test_sqd_with_handmade_counts_respects_variational_bound():
    num_orbitals = 2
    nelec = (1, 1)
    hamiltonian, exact_energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(
        num_orbitals,
        nelec=nelec,
    )
    # 4 qubits: spin-down in bits [3, 2], spin-up in bits [1, 0]; e.g. "0101" -> (alpha=01, beta=01)
    handmade_counts = {
        "0101": 60,
        "1010": 40,
        "0110": 30,
        "1001": 20,
    }

    result = sqd_mod.run_sqd_postprocess(
        handmade_counts,
        hamiltonian,
        num_iterations=2,
        samples_per_batch=16,
        num_batches=2,
        seed=11,
    )

    assert isinstance(result.energy, float)
    assert np.isfinite(result.energy)
    assert result.subspace_dim >= 1
    assert result.num_iterations == 2
    assert result.energy >= exact_energy - 1e-9


def test_orbital_occupancies_sum_to_electron_counts():
    num_orbitals = 2
    nelec = (1, 1)
    hamiltonian, _ = hamiltonian_mod.get_siam_hamiltonian_and_energy(
        num_orbitals,
        nelec=nelec,
    )
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=2,
        shots=256,
        seed=7,
        two_qubit_depolarizing_prob=0.02,
    )
    bs, probs = counts_to_arrays(counts)
    post_bs, _ = postselect_by_hamming_right_and_left(
        bs, probs, hamming_right=nelec[0], hamming_left=nelec[1]
    )
    ci_strs = bitstring_matrix_to_ci_strs(post_bs, num_orbitals)
    sci_res = solve_sci_batch(
        [ci_strs], hamiltonian.h1e, hamiltonian.h2e, num_orbitals, nelec
    )[0]

    occ_a, occ_b = sqd_mod._unpack_orbital_occupancies(sci_res, num_orbitals)
    assert np.isclose(np.sum(occ_a), nelec[0], atol=1e-6)
    assert np.isclose(np.sum(occ_b), nelec[1], atol=1e-6)


def test_recovery_adds_configurations_on_noisy_six_orbital_sample():
    num_orbitals = 6
    nelec = (3, 3)
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=2,
        shots=2000,
        seed=23,
        two_qubit_depolarizing_prob=0.02,
    )
    raw_bs, raw_probs = counts_to_arrays(counts)
    raw_probs = raw_probs / np.sum(raw_probs)

    post_bs, _ = postselect_by_hamming_right_and_left(
        raw_bs, raw_probs, hamming_right=nelec[0], hamming_left=nelec[1]
    )
    post_set = {row.tobytes() for row in np.asarray(post_bs)}

    occ = np.full(num_orbitals, 0.5, dtype=np.float64)
    recovered_bs, _ = recover_configurations(
        raw_bs, raw_probs, (occ, occ), nelec[0], nelec[1], rand_seed=23
    )
    recovered_post_bs, _ = postselect_by_hamming_right_and_left(
        np.asarray(recovered_bs),
        np.full(np.asarray(recovered_bs).shape[0], 1.0 / np.asarray(recovered_bs).shape[0]),
        hamming_right=nelec[0],
        hamming_left=nelec[1],
    )
    new_configs = [
        row for row in np.asarray(recovered_post_bs) if row.tobytes() not in post_set
    ]
    assert len(new_configs) > 0


def test_sqd_six_orbital_siam_configuration_recovery():
    num_orbitals = 6
    nelec = (3, 3)
    hamiltonian, exact_energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(
        num_orbitals,
        nelec=nelec,
    )
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=2,
        shots=512,
        seed=19,
        two_qubit_depolarizing_prob=0.02,
    )

    result = sqd_mod.run_sqd_postprocess(
        counts,
        hamiltonian,
        num_iterations=3,
        samples_per_batch=32,
        num_batches=2,
        seed=19,
    )

    assert isinstance(result.energy, float)
    assert np.isfinite(result.energy)
    assert result.subspace_dim > 1
    assert result.num_iterations == 3
    assert result.energy >= exact_energy - 1e-9


def test_sqd_invalid_inputs_and_empty_postselection_raise_value_error():
    hamiltonian, _ = hamiltonian_mod.get_siam_hamiltonian_and_energy(2, nelec=(1, 1))
    with pytest.raises(ValueError):
        sqd_mod.run_sqd_postprocess({}, hamiltonian)
    with pytest.raises(ValueError):
        sqd_mod.run_sqd_postprocess({"0101": 10}, hamiltonian, num_iterations=0)
    # All-zero bitstrings have Hamming weight (0, 0) != (1, 1)
    with pytest.raises(ValueError):
        sqd_mod.run_sqd_postprocess({"0000": 20}, hamiltonian)