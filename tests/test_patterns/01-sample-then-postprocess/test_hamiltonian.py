"""
Unit tests for SIAM Hamiltonian and exact ground-state energy.
"""

import itertools
import sys
from importlib import util
from pathlib import Path

import numpy as np
import pytest

SRC = (
    Path(__file__).resolve().parents[3]
    / "patterns"
    / "01-sample-then-postprocess"
    / "hamiltonian.py"
)
spec = util.spec_from_file_location("pattern01_hamiltonian", SRC)
hamiltonian_mod = util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
sys.modules[spec.name] = hamiltonian_mod
spec.loader.exec_module(hamiltonian_mod)


def _brute_force_jw_ground_state(
    num_orbitals: int,
    h1e: np.ndarray,
    h2e: np.ndarray,
    nelec: tuple[int, int],
) -> float:
    """
    Return exact ground-state energy via dense Jordan-Wigner in `nelec` sector.
    """
    n_alpha, n_beta = nelec
    n_qubits = 2 * num_orbitals
    dim = 1 << n_qubits

    eye2 = np.eye(2, dtype=np.complex128)
    pauli_z = np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128)
    jw_plus = np.array([[0.0, 1.0], [0.0, 0.0]], dtype=np.complex128)
    jw_minus = np.array([[0.0, 0.0], [1.0, 0.0]], dtype=np.complex128)

    def _jw_op(site: int, is_creation: bool) -> np.ndarray:
        ops = [
            pauli_z
            if q < site
            else ((jw_plus if is_creation else jw_minus) if q == site else eye2)
            for q in range(n_qubits)
        ]
        out = ops[0]
        for op in ops[1:]:
            out = np.kron(out, op)
        return out

    cre = [_jw_op(q, True) for q in range(n_qubits)]
    ann = [_jw_op(q, False) for q in range(n_qubits)]

    ham = np.zeros((dim, dim), dtype=np.complex128)
    for spin_offset in (0, num_orbitals):
        for p in range(num_orbitals):
            for q in range(num_orbitals):
                c1 = float(h1e[p, q])
                if c1 != 0.0:
                    ham += c1 * (cre[spin_offset + p] @ ann[spin_offset + q])

    for p in range(num_orbitals):
        for q in range(num_orbitals):
            for r in range(num_orbitals):
                for s in range(num_orbitals):
                    c2 = 0.5 * float(h2e[p, q, r, s])
                    if c2 == 0.0:
                        continue
                    for s1 in (0, num_orbitals):
                        for s2 in (0, num_orbitals):
                            ham += c2 * (cre[s1 + p] @ cre[s2 + r] @ ann[s2 + s] @ ann[s1 + q])

    sector_indices: list[int] = []
    for occ_a in itertools.combinations(range(num_orbitals), n_alpha):
        mask_a = sum(1 << orb for orb in occ_a)
        for occ_b in itertools.combinations(range(num_orbitals), n_beta):
            mask_b = sum(1 << orb for orb in occ_b)
            sector_indices.append(mask_a | (mask_b << num_orbitals))

    sum_ham = ham[np.ix_(sector_indices, sector_indices)]
    vals = np.linalg.eigvalsh(sum_ham)
    return float(np.min(np.real(vals)))


def test_six_orbital_siam():
    hamiltonian, energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(6)
    assert hamiltonian.num_orbitals == 6
    assert hamiltonian.num_qubits == 12
    assert hamiltonian.fci_dim == 400
    assert hamiltonian.h1e.shape == (6, 6)
    assert hamiltonian.h2e.shape == (6, 6, 6, 6)
    assert energy == pytest.approx(-10.870285932959, abs=1e-10)


def test_eight_orbital_siam_reference_energy():
    hamiltonian, energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(8)
    assert hamiltonian.num_orbitals == 8
    assert hamiltonian.num_qubits == 16
    assert energy == pytest.approx(-13.42249, abs=1e-5)


def test_non_siam_h2e_matches_brute_force_jw():
    rng = np.random.default_rng(7)
    n_orb = 3
    nelec = (2, 1)

    raw_h1 = rng.normal(size=(n_orb, n_orb))
    h1e = 0.5 * (raw_h1 + raw_h1.T)

    base = rng.normal(size=(n_orb, n_orb, n_orb, n_orb))
    h2e = 0.5 * (base + np.swapaxes(np.swapaxes(base, 0, 1), 2, 3))
    h2e = 0.5 * (h2e + np.transpose(h2e, (2, 3, 0, 1)))

    ham_obj = hamiltonian_mod.SIAMHamiltonian(
        num_orbitals=n_orb,
        h1e=h1e,
        h2e=h2e,
        nelec=nelec,
        fci_dim=hamiltonian_mod.fci_dimension(n_orb, nelec),
    )
    got_energy = hamiltonian_mod.exact_ground_state_energy(ham_obj)
    ref_energy = _brute_force_jw_ground_state(n_orb, h1e, h2e, nelec)
    assert got_energy == pytest.approx(ref_energy, abs=1e-10)


def test_nonzero_impurity_index_open_bath():
    h1e, h2e = hamiltonian_mod.build_siam_integrals(
        4, v=1.2, t=0.8, u=6.0, impurity_index=2
    )
    assert h1e[2, 2] == pytest.approx(-3.0)
    assert h2e[2, 2, 2, 2] == pytest.approx(6.0)
    # Bath chain over [0, 1, 3] -> links (0, 1) and (1, 3); impurity couples to 0.
    assert h1e[0, 1] == pytest.approx(-0.8)
    assert h1e[1, 3] == pytest.approx(-0.8)
    assert h1e[2, 0] == pytest.approx(-1.2)
    assert h1e[0, 2] == pytest.approx(-1.2)

    ham_obj = hamiltonian_mod.SIAMHamiltonian(
        num_orbitals=4,
        h1e=h1e,
        h2e=h2e,
        nelec=(2, 2),
        fci_dim=hamiltonian_mod.fci_dimension(4, (2, 2)),
    )
    got_energy = hamiltonian_mod.exact_ground_state_energy(ham_obj)
    ref_energy = _brute_force_jw_ground_state(4, h1e, h2e, (2, 2))
    assert got_energy == pytest.approx(ref_energy, abs=1e-10)


def test_invalid_inputs_raise_value_error():
    with pytest.raises(ValueError):
        hamiltonian_mod.get_siam_hamiltonian_and_energy(3, nelec=(4, 1))

    with pytest.raises(ValueError):
        hamiltonian_mod.get_siam_hamiltonian_and_energy(3, nelec=(-1, 1))

    with pytest.raises(ValueError):
        hamiltonian_mod.build_siam_integrals(4, impurity_index=4)

    with pytest.raises(ValueError):
        hamiltonian_mod.build_siam_integrals(1)