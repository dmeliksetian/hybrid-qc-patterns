from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister


def _gen_rep_code(d: int, r: int) -> QuantumCircuit:
    if d < 2:
        raise ValueError(f"Distance d must be >= 2, got {d}")
    if r < 1:
        raise ValueError(f"Rounds r must be >= 1, got {r}")

    data = QuantumRegister(d, "data")
    ancillae = QuantumRegister(d - 1, "anc")
    readout = ClassicalRegister(d, "readout")
    syndromes = [ClassicalRegister(d - 1, f"syn_{rnd}") for rnd in range(r)]

    qc = QuantumCircuit(data, ancillae, *syndromes, readout)

    for rnd in range(r):
        # Stabilizers
        for i in range(d - 1):
            qc.cx(data[i], ancillae[i])
        for i in range(d - 1):
            qc.cx(data[i + 1], ancillae[i])

        qc.barrier()
        qc.id(data)
        qc.measure(ancillae, syndromes[rnd])
        qc.reset(ancillae)
        qc.barrier()

    qc.measure(data, readout)
    return qc
