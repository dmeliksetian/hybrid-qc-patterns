"""
Unit tests for SIAM Hamiltonian and exact ground-state energy.
"""

import math
import sys
from importlib import util
from pathlib import Path

import pytest

SRC = (
    Path(__file__).resolve().parents[3]
    / "patterns"
    / "01-sample-then-postprocess"
    / "hamiltonian.py"
)
spec = util.spec_from_file_location("pattern01_hamiltonian", SRC)
hamiltonian_mod = util.module_from_spec(spec)
assert spec.loader is not None
sys.modules[spec.name] = hamiltonian_mod
spec.loader.exec_module(hamiltonian_mod)


def test_six_orbital_siam():
    hamiltonian, energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(6)
    assert hamiltonian.num_orbitals == 6
    assert hamiltonian.num_qubits == 12
    assert hamiltonian.fci_dim == 400
    assert hamiltonian.h1e.shape == (6, 6)
    assert hamiltonian.h2e.shape == (6, 6, 6, 6)
    assert math.isfinite(energy)


def test_eight_orbital_siam_reference_energy():
    hamiltonian, energy = hamiltonian_mod.get_siam_hamiltonian_and_energy(8)
    assert hamiltonian.num_orbitals == 8
    assert hamiltonian.num_qubits == 16
    assert energy == pytest.approx(-13.42249, abs=1e-5)
