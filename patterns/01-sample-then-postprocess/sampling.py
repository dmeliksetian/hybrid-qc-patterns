"""
Seeded particle-number-conserving XX+YY brickwork circuit and sampler.
"""

from __future__ import annotations

import os
from collections.abc import Callable

import numpy as np
from qiskit import QuantumCircuit, transpile
from qiskit.circuit.library import XXPlusYYGate
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel, depolarizing_error

SamplerFn = Callable[[QuantumCircuit, int, int | None, float | None], dict[str, int]]
_TWO_QUBIT_BASIS_GATES = ("cx", "ecr", "cz", "rxx", "ryy")


def _validate_inputs(
    num_orbitals: int,
    nelec: tuple[int, int],
    num_layers: int,
    shots: int,
    two_qubit_depolarizing_prob: float | None,
) -> tuple[int, int]:
    """
    Validate orbital count, electron sector, layer count, shots, and noise prob.
    """
    if num_orbitals < 1:
        raise ValueError("num_orbitals must be >= 1")
    if num_layers < 1:
        raise ValueError("num_layers must be >= 1")
    if shots < 1:
        raise ValueError("shots must be >= 1")
    if len(nelec) != 2:
        raise ValueError("nelec must be a (n_alpha, n_beta) pair")

    n_alpha_raw, n_beta_raw = nelec
    if (
        isinstance(n_alpha_raw, bool)
        or isinstance(n_beta_raw, bool)
        or not isinstance(n_alpha_raw, (int, np.integer))
        or not isinstance(n_beta_raw, (int, np.integer))
    ):
        raise ValueError("nelec enteries must be integers")

    n_alpha, n_beta = int(n_alpha_raw), int(n_beta_raw)
    if not (0 <= n_alpha <= num_orbitals and 0 <= n_beta <= num_orbitals):
        raise ValueError(
            f"nelec={(n_alpha, n_beta)} must satisfy 0 <= n_alpha, n_beta <= {num_orbitals}"
        )

    if two_qubit_depolarizing_prob is not None and not (
        0.0 <= two_qubit_depolarizing_prob <= 1.0
    ):
        raise ValueError("two_qubit_depolarizing_prob must be in [0.0, 1.0]")

    return n_alpha, n_beta


def _brickwork_pairs(start: int, end: int, parity: int) -> list[tuple[int, int]]:
    """
    Return nearest-neighbour qubit pairs for a brickwork layer on `[start, end)`.
    """
    first = start + parity
    return [(idx, idx+1) for idx in range(first, end - 1, 2)]


def build_xx_plus_yy_brickwork_circuit(
    num_orbitals: int,
    nelec: tuple[int, int],
    *,
    num_layers: int = 2,
    seed: int | None = None,
) -> QuantumCircuit:
    """
    Build a seeded, particle-number-conserving XX+YY brickwork circuit.

    `num_orbitals` is the spatial orbital count (`2 * num_orbitals` qubits,
    with spin-up in `[0, num_orbitals)` and spin-down in 
    `[num_orbitals, 2 * num_orbitals)`). Angles are sampled from 
    `np.random.default_rng(seed)`. With noise off, measuring the circuit yields
    only bitstrings of Hamming weight `n_alpha + n_beta`. Bitstrings use 
    Qiskit ordering with qubit `0` on the right.
    """
    n_alpha, n_beta = _validate_inputs(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=num_layers,
        shots=1,
        two_qubit_depolarizing_prob=None,
    )
    rng = np.random.default_rng(seed)
    num_qubits = 2 * num_orbitals
    qc = QuantumCircuit(num_qubits, num_qubits)

    for orb in range(n_alpha):
        qc.x(orb)
    for orb in range(n_beta):
        qc.x(num_orbitals + orb)

    for layer in range(num_layers):
        parity = layer % 2
        pairs = _brickwork_pairs(0, num_orbitals, parity) + \
                _brickwork_pairs(num_orbitals, num_qubits, parity)
        for q0, q1 in pairs:
            theta = float(rng.uniform(-np.pi, np.pi))
            qc.append(XXPlusYYGate(theta, beta=0.0), [q0, q1])

    qc.measure(range(num_qubits), range(num_qubits))
    return qc


def _build_two_qubit_noise_model(
    prob: float,
    basis_gates: list[str] | None = None,
) -> NoiseModel:
    """
    Return an non-empty Aer `NoiseModel` with two-qubit depolarizing error `prob`.
    """
    noise_model = NoiseModel()
    error_2q = depolarizing_error(prob, 2)
    candidates = set(_TWO_QUBIT_BASIS_GATES)
    if basis_gates:
        candidates.update(
            gate for gate in basis_gates if gate in _TWO_QUBIT_BASIS_GATES
        )

    added_count = 0
    for gate in sorted(candidates):
        noise_model.add_all_qubit_quantum_error(error_2q, [gate])
        added_count += 1
    
    if added_count == 0:
        raise RuntimeError(
            "Two-qubit noise model has no quantum errors; refusing noiseless run."
        )
    return noise_model


def _sample_on_aer(
    circuit: QuantumCircuit,
    shots: int,
    seed: int | None,
    two_qubit_depolarizing_prob: float | None,
) -> dict[str, int]:
    """
    Execute `circuit` on AerSimulator and return bistring counts.
    """
    simulator = AerSimulator(seed_simulator=seed)
    has_noise = (
        two_qubit_depolarizing_prob is not None
        and two_qubit_depolarizing_prob > 0.0
    )
    basis_gates = list(simulator.configuration().basis_gates)
    noise_model = (
        _build_two_qubit_noise_model(two_qubit_depolarizing_prob, basis_gates)
        if has_noise
        else None
    )
    compiled = transpile(
        circuit,
        backend=simulator,
        basis_gates=None,
        coupling_map=None,
        seed_transpiler=seed,
    )
    job = simulator.run(
        compiled,
        shots=shots,
        noise_model=noise_model,
        seed_simulator=seed,
    )
    raw_counts = job.result().get_counts(compiled)
    return {str(bitstring): int(count) for bitstring, count in raw_counts.items()}


def sample_circuit_counts(
    circuit: QuantumCircuit,
    *,
    shots: int = 1024,
    seed: int | None = None,
    two_qubit_depolarizing_prob: float | None = None,
    sampler: SamplerFn | None = None,
    backend: str | None = None,
) -> dict[str, int]:
    """
    Sample bitstring counts for `circuit`, defaulting to local Aer.

    Keeps sampler/backend execution behind one function so a custom sampler or 
    hardware sampler (`ExecutorSampler` when `HYBRID_BACKEND` / `backend` is 
    `"ibm-quantum-compute-service"`) can be passed without changing callers.
    When `two_qubit_depolarization_prob > 0` on Aer, noise is applied per 
    decomposed two-qubit gate (`rxx` / `ryy` / two-qubit basis gates), not once 
    per composite `XXPlusYYGate`. Bitstrings use Qiskit ordering with qubit `0`
    on the right.
    """
    _validate_inputs(
        num_orbitals=max(1, circuit.num_qubits // 2),
        nelec=(0, 0),
        num_layers=1,
        shots=shots,
        two_qubit_depolarizing_prob=two_qubit_depolarizing_prob,
    )
    if sampler is not None:
        counts = sampler(circuit, shots, seed, two_qubit_depolarizing_prob)
        return {str(bitstring): int(count) for bitstring, count in counts.items()}

    selected_backend = (
        backend if backend is not None
        else os.environ.get("HYBRID_BACKEND", "aer")
    )
    if selected_backend == "aer":
        return _sample_on_aer(circuit, shots, seed, two_qubit_depolarizing_prob)
    
    if selected_backend == "ibm-quantum-compute-service":
        raise NotImplementedError(
            "Pass a `sampler` callable/wrapper for ibm-quantum-compute-service "
            "or write ExecutorSampler in the sample stage."
        )
    raise ValueError(f"Unsupported backend: {selected_backend!r}")


def sample_siam_brickwork_counts(
    num_orbitals: int,
    nelec: tuple[int, int],
    *,
    num_layers: int = 2,
    shots: int = 1024,
    seed: int | None = None,
    two_qubit_depolarizing_prob: float | None = None,
    sampler: SamplerFn | None = None,
    backend: str | None = None,
) -> dict[str, int]:
    """
    Build the XX+YY brickwork circuit and return sampled bitstring counts.
    """
    _validate_inputs(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=num_layers,
        shots=shots,
        two_qubit_depolarizing_prob=two_qubit_depolarizing_prob,
    )
    circuit = build_xx_plus_yy_brickwork_circuit(
        num_orbitals=num_orbitals,
        nelec=nelec,
        num_layers=num_layers,
        seed=seed,
    )
    return sample_circuit_counts(
        circuit,
        shots=shots,
        seed=seed,
        two_qubit_depolarizing_prob=two_qubit_depolarizing_prob,
        sampler=sampler,
        backend=backend,
    )