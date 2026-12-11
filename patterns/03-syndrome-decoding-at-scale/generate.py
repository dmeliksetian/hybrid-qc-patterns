import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister, transpile
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel, depolarizing_error, pauli_error


def _gen_rep_code(d: int, r: int) -> QuantumCircuit:
    """Build bit flip repetition code circuit: odd distance d (= data qubits) and r rounds."""
    if d < 3 or d % 2 == 0:
        raise ValueError(f"Code distance d must be an odd integer >= 3, got {d}")
    if r < 1:
        raise ValueError(f"Rounds r must be >= 1, got {r}")

    data = QuantumRegister(d, "data")
    ancillae = QuantumRegister(d - 1, "anc")
    readout = ClassicalRegister(d, "readout")
    syndromes = [ClassicalRegister(d - 1, f"syn_{rnd}") for rnd in range(r)]

    qc = QuantumCircuit(data, ancillae, *syndromes, readout)

    for rnd in range(r):
        # Stabilizers
        qc.delay(1, data[d-1])
        for i in range(d - 1):
            qc.cx(data[i], ancillae[i])
        qc.delay(1, data[0])
        for i in range(d - 1):
            qc.cx(data[i + 1], ancillae[i])

        qc.barrier()
        qc.id(data)
        qc.measure(ancillae, syndromes[rnd])
        qc.reset(ancillae)
        qc.barrier()

    qc.measure(data, readout)
    return qc


def _gen_noise(
        p_gate1: float, p_gate2: float,
        p_reset: float, p_meas: float, 
        p_idle_gate: float, p_idle_meas: float
) -> NoiseModel:
    for p in (p_gate1, p_gate2, p_reset, p_meas, p_idle_gate, p_idle_meas):
        if p < 0 or p > 1:
            raise ValueError(f"Noise level p must be [0, 1], got {p}")

    # p_gate1 only activates if H gates are present (phase flip rep code, surface code, ...)
    error_gate1 = depolarizing_error(p_gate1, 1)
    error_gate2 = depolarizing_error(p_gate2, 2)
    error_reset = pauli_error([('X', p_reset), ('I', 1 - p_reset)])
    error_meas = pauli_error([('X', p_meas), ('I', 1 - p_meas)])
    error_idle_gate = depolarizing_error(p_idle_gate, 1)
    error_idle_meas = depolarizing_error(p_idle_meas, 1)

    noise_model = NoiseModel()
    noise_model.add_all_qubit_quantum_error(error_gate1, ["h"])
    noise_model.add_all_qubit_quantum_error(error_gate2, ["cx"])
    noise_model.add_all_qubit_quantum_error(error_reset, ["reset"])
    noise_model.add_all_qubit_quantum_error(error_meas, ["measure"])
    noise_model.add_all_qubit_quantum_error(error_idle_gate, ["delay"])
    noise_model.add_all_qubit_quantum_error(error_idle_meas, ["id"])

    return noise_model

def _si1000_noise(p: float) -> NoiseModel:
    if p < 0 or p > 0.2:
        raise ValueError(f"Noise level p must be [0, 0.2], got {p}")
    return _gen_noise(p/10, p, 2*p, 5*p, p/10, 2*p)

def _sample_memory(d: int, r: int, p: float, shots: int, seed: int = 42) -> list[str]:
    """Sample bit-flip (Z-basis) repetition-code shots for odd distance d and r rounds."""
    if shots < 1:
        raise ValueError(f"Shots must be >= 1, got {shots}")
    rc = _gen_rep_code(d, r)
    noise_model = _si1000_noise(p)
    sim = AerSimulator(method="stabilizer", noise_model=noise_model)
    isa = transpile(rc, backend=sim, optimization_level=0)
    res = sim.run(isa, shots=shots, memory=True, seed_simulator=seed).result()
    return res.get_memory()

def _to_syndromes(mem: list[str], d: int, r: int) -> tuple[np.ndarray, np.ndarray]:
    """Parse Aer memory strings into uint8 (raw_syn, final_data) arrays."""
    shots = len(mem)
    raw_syn = np.empty((shots, r, d - 1), dtype=np.uint8)
    final_data = np.empty((shots, d), dtype=np.uint8)
    for s_idx, row in enumerate(mem):
        regs = row.split(" ")[::-1]     # [syn_0, ..., syn_{r-1}, readout]
        for rnd in range(r):
            raw_syn[s_idx, rnd] = [int(b) for b in regs[rnd][::-1]]
        final_data[s_idx] = [int(b) for b in regs[r][::-1]]
    return raw_syn, final_data

def _to_dets_obs(
    raw_syndromes: np.ndarray, final_data: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Convert (raw_syndromes, final_data) into flattened detectors and data[0] observable flips."""
    shots, _, _ = raw_syndromes.shape
    final_syn = (final_data[:, :-1] ^ final_data[:, 1:]).astype(np.uint8)
    all_syn = np.concatenate([raw_syndromes, final_syn[:, None, :]], axis=1)

    det_events = np.zeros_like(all_syn, dtype=np.uint8)
    det_events[:, 0, :] = all_syn[:, 0, :]
    det_events[:, 1:, :] = all_syn[:, 1:, :] ^ all_syn[:, :-1, :]

    # Logical Z observable for |0...0> initial state (tracked via data[0]).
    observables = final_data[:, 0].astype(np.uint8)
    return det_events.reshape(shots, -1), observables
