"""
Unit tests for SQD configuration recovery and SCI subspace diagonalization.
"""

import sys
from importlib import util
from pathlib import Path

import pytest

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
        num_batches=1,
        seed=11,
    )

    assert isinstance(result.energy, float)
    assert result.subspace_dim >= 1
    assert result.num_iterations == 2
    assert result.energy >= exact_energy - 1e-9


def test_sqd_with_sampled_counts_on_small_system_respects_variational_bound():
    num_orbitals = 2
    nelec = (1, 1)
    hamiltonian, exact_energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(
        num_orbitals,
        nelec=nelec,
    )
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=2,
        shots=256,
        seed=7,
        two_qubit_depolarizing_prob=0.05,
    )

    result = sqd_mod.run_sqd_postprocess(
        counts,
        hamiltonian,
        num_iterations=2,
        samples_per_batch=32,
        num_batches=1,
        seed=7,
    )

    assert isinstance(result.energy, float)
    assert result.subspace_dim >= 1
    assert result.num_iterations == 2
    assert result.energy >= exact_energy - 1e-9


def test_sqd_invalid_inputs_raise_value_error():
    hamiltonian, _ = hamiltonian_mod.get_siam_hamiltonian_and_energy(2, nelec=(1, 1))
    with pytest.raises(ValueError):
        sqd_mod.run_sqd_postprocess({}, hamiltonian)
    with pytest.raises(ValueError):
        sqd_mod.run_sqd_postprocess({"0101": 10}, hamiltonian, num_iterations=0)