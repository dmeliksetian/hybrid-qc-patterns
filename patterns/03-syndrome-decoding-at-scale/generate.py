import argparse
import json
import os
import struct
import tempfile
from pathlib import Path

import numpy as np
from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister, transpile
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel, depolarizing_error, pauli_error

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

STAGE = "generate"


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
    """Sample bit-flip (Z-basis) repetition-code shots for odd distance d and r rounds.

    Returns a list of `shots` strings, each formatted as space-separated registers
        `readout syn_{r-1} ... syn_0` each in Qiskit bit order.
    """
    if shots < 1:
        raise ValueError(f"Shots must be >= 1, got {shots}")
    rc = _gen_rep_code(d, r)
    noise_model = _si1000_noise(p)
    sim = AerSimulator(method="stabilizer", noise_model=noise_model)
    # optimization_level >= 1 strips id gates used for SI1000 idle noise.
    isa = transpile(rc, backend=sim, optimization_level=0)
    res = sim.run(isa, shots=shots, memory=True, seed_simulator=seed).result()
    return res.get_memory()

def _to_syndromes(mem: list[str], d: int, r: int) -> tuple[np.ndarray, np.ndarray]:
    """Parse Aer memory strings into uint8 (raw_syn, final_data) arrays.

    Returns:
    - raw_syn: (shots, r, d - 1) uint8, ancilla bits anc_0..anc_{d-2} per round.
    - final_data: (shots, d) uint8, final readout bits data_0..data_{d-1}.
    """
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
    """Convert (raw_syndromes, final_data) to detection events and observable flips.

    Computes round-to-round XORs (syn_0, syn_t ^ syn_{t-1}, ..., final_syn ^ syn_{r-1}).

    Returns:
    - detectors: (shots, (r + 1) * (d - 1)) uint8 detection events in round-major order.
    - observables: (shots,) uint8 ground-truth logical Z flips on |0...0> (final_data[:, 0]).
    """
    shots, _, _ = raw_syndromes.shape
    final_syn = (final_data[:, :-1] ^ final_data[:, 1:]).astype(np.uint8)
    all_syn = np.concatenate([raw_syndromes, final_syn[:, None, :]], axis=1)

    det_events = np.zeros_like(all_syn, dtype=np.uint8)
    det_events[:, 0, :] = all_syn[:, 0, :]
    det_events[:, 1:, :] = all_syn[:, 1:, :] ^ all_syn[:, :-1, :]

    # Logical Z observable for |0...0> initial state (tracked via data[0]).
    observables = final_data[:, 0].astype(np.uint8)
    return det_events.reshape(shots, -1), observables

def _atomic_savez(path: Path, **arrays: np.ndarray) -> None:
    """Write a .npz archive atomically via a temporary file in the same directory."""
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.stem}.", suffix=".npz.tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            np.savez(fh, **arrays)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

def _chunkify(
    shots_dir: Path,
    chunks_path: Path,
    d: int,
    r: int,
    p: float,
    shots: int,
    chunk_size: int = 5000,
    seed: int = 42,
    decoder: str = "bplsd-minsum",
) -> list[dict]:
    """Sample deterministic chunks, write shots/<id>.npz atomically, and record chunks.json."""
    if shots < 1:
        raise ValueError(f"shots must be >= 1, got {shots}")
    if chunk_size < 1:
        raise ValueError(f"chunk_size must be >= 1, got {chunk_size}")

    shots_dir.mkdir(parents=True, exist_ok=True)
    n_chunks = (shots + chunk_size - 1) // chunk_size
    p_words = np.frombuffer(struct.pack("!d", float(p)), dtype=np.uint32).tolist()
    children = np.random.SeedSequence([seed, d, r, *p_words]).spawn(n_chunks)

    chunks: list[dict] = []
    for chunk_id, child in enumerate(children):
        n_shots = min(chunk_size, shots - chunk_id * chunk_size)
        chunk_seed = int(child.generate_state(1, dtype=np.uint32)[0])
        mem = _sample_memory(d, r, p, n_shots, seed=chunk_seed)
        raw_syn, final_data = _to_syndromes(mem, d, r)
        detectors, observables = _to_dets_obs(raw_syn, final_data)

        meta = {
            "chunk_id": chunk_id,
            "d": d,
            "r": r,
            "p": p,
            "shots": n_shots,
            "seed": chunk_seed,
            "decoder": decoder,
        }
        _atomic_savez(
            shots_dir / f"{chunk_id}.npz",
            detectors=detectors,
            observables=observables,
            final_data=final_data,
            meta_json=np.bytes_(json.dumps(meta).encode("utf-8")),
        )
        chunks.append(meta)

    atomic_write_json(chunks_path, chunks)
    return chunks

def main(argv: list[str] | None = None) -> None:
    """Generate deterministic repetition-code syndrome chunks in a run directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--d", type=int, default=5, help="odd code distance (data qubits)")
    parser.add_argument("--r", type=int, default=4, help="number of syndrome rounds")
    parser.add_argument("--p", type=float, default=0.005, help="SI1000 physical error rate")
    parser.add_argument("--shots", type=int, default=50000, help="total shots across all chunks")
    parser.add_argument("--chunk-size", type=int, default=5000, help="shots per chunk")
    parser.add_argument("--seed", type=int, default=42, help="base RNG seed")
    parser.add_argument("--decoder", default="bplsd-minsum", help="target decoder name")
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    with run.stage(STAGE):
        _chunkify(
            shots_dir=run.path / "shots",
            chunks_path=run.path / "chunks.json",
            d=args.d,
            r=args.r,
            p=args.p,
            shots=args.shots,
            chunk_size=args.chunk_size,
            seed=args.seed,
            decoder=args.decoder,
        )

if __name__ == "__main__":
    main()
