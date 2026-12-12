import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from qiskit import QuantumCircuit, transpile
from qiskit_aer import AerSimulator

from hybrid_patterns.rundir import RunDir

PATTERN = Path(__file__).resolve().parents[3] / "patterns" / "03-syndrome-decoding-at-scale"



def _nontrivial_shots(qc, noise_model, shots=2000, seed=1):
    sim = AerSimulator(method="stabilizer", noise_model=noise_model, seed_simulator=seed)
    counts = sim.run(qc, shots=shots).result().get_counts()
    return sum(n for bits, n in counts.items() if "1" in bits)

def _load_generate():
    spec = importlib.util.spec_from_file_location("pattern03_generate", PATTERN / "generate.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


generate = _load_generate()


def test_gen_rep_code_structure():
    qc = generate._gen_rep_code(d=5, r=4)
    assert qc.num_qubits == 9
    assert qc.num_clbits == 21
    assert [reg.name for reg in qc.qregs] == ["data", "anc"]
    assert [reg.name for reg in qc.cregs] == ["syn_0", "syn_1", "syn_2", "syn_3", "readout"]
    ops = qc.count_ops()
    assert ops["cx"] == 32
    assert ops["id"] == 20
    assert ops["reset"] == 16
    assert ops["measure"] == 21
    assert ops["delay"] == 8

@pytest.mark.parametrize(("d", "r"), [(1, 2), (2, 2), (4, 2), (3, 0)])
def test_gen_rep_code_rejects_invalid_params(d, r):
    with pytest.raises(ValueError):
        generate._gen_rep_code(d, r)

def test_si1000_noise():
    nm = generate._si1000_noise(p=0.005)
    for inst in "cx", "delay", "id", "measure", "reset":
        assert inst in nm.noise_instructions

def test_si1000_noise_ideal():
    nm = generate._si1000_noise(0.0)
    assert nm.is_ideal()
    assert nm.noise_instructions == []

@pytest.mark.parametrize("p", [-0.01, 0.3])
def test_si1000_noise_rejects_invalid_params(p):
    with pytest.raises(ValueError):
        generate._si1000_noise(p)

def test_idle_meas_noise_survives_untranspiled_and_opt0():
    nm = generate._gen_noise(0, 0, 0, 0, 0, 0.5)
    qc = generate._gen_rep_code(d=3, r=2)
    sim = AerSimulator(method="stabilizer", noise_model=nm)
    assert _nontrivial_shots(qc, nm) > 0
    assert _nontrivial_shots(transpile(qc, sim, optimization_level=0), nm) > 0

def test_sample_memory():
    assert generate._sample_memory(3, 2, 0.0, shots=10, seed=1) == ["000 00 00"] * 10
    syn1 = generate._sample_memory(3, 2, 0.005, shots=10, seed=7)
    syn2 = generate._sample_memory(3, 2, 0.005, shots=10, seed=7)
    assert syn1 == syn2

def test_to_syndromes_ordering():
    raw_syn, final_data = generate._to_syndromes(["100 01 10"], d=3, r=2)
    assert raw_syn.dtype == np.uint8 and final_data.dtype == np.uint8
    assert np.array_equal(raw_syn[0, 0], [0, 1])   # syn_0
    assert np.array_equal(raw_syn[0, 1], [1, 0])   # syn_1
    assert np.array_equal(final_data[0], [0, 0, 1])  # readout

def test_to_syndromes_with_data_flip():
    base = generate._gen_rep_code(d=3, r=2)
    prep = QuantumCircuit(*base.qregs, *base.cregs)
    prep.x(prep.qubits[0])  # flip data[0]
    qc = prep.compose(base)
    mem = AerSimulator(method="stabilizer").run(qc, shots=5, memory=True).result().get_memory()
    raw_syn, final_data = generate._to_syndromes(mem, d=3, r=2)
    assert np.all(raw_syn == np.array([1, 0], dtype=np.uint8))
    assert np.all(final_data == np.array([1, 0, 0], dtype=np.uint8))

def test_to_dets_obs():
    # Shot 0: data[0] flip before round 0 -> det(0,0) and obs=1
    # Shot 1: anc[1] meas error at round 0 -> det(0,1), det(1,1), obs=0
    # Shot 2: data[1] flip before final readout -> det(2,0), det(2,1), obs=0
    raw_syn = np.array(
        [
            [[1, 0], [1, 0]],
            [[0, 1], [0, 0]],
            [[0, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )
    final_data = np.array([[1, 0, 0], [0, 0, 0], [0, 1, 0]], dtype=np.uint8)
    dets, obs = generate._to_dets_obs(raw_syn, final_data)

    assert dets.dtype == np.uint8 and obs.dtype == np.uint8
    assert dets.shape == (3, 6)
    assert np.array_equal(dets[0], [1, 0, 0, 0, 0, 0]) and obs[0] == 1
    assert np.array_equal(dets[1], [0, 1, 0, 1, 0, 0]) and obs[1] == 0
    assert np.array_equal(dets[2], [0, 0, 0, 0, 1, 1]) and obs[2] == 0

def test_chunkify(tmp_path):
    shots_dir = tmp_path / "shots"
    chunks_path = tmp_path / "chunks.json"
    chunks = generate._chunkify(shots_dir, chunks_path, d=3, r=2, p=0.005, shots=12, chunk_size=5)

    assert [c["shots"] for c in chunks] == [5, 5, 2]
    saved_chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    assert saved_chunks == chunks

    with np.load(shots_dir / "0.npz", allow_pickle=False) as npz:
        assert npz["detectors"].shape == (5, 6)
        assert npz["observables"].shape == (5,)
        assert npz["final_data"].shape == (5, 3)
        meta = json.loads(npz["meta_json"].tobytes().decode("utf-8"))
        assert meta == chunks[0]

    with np.load(shots_dir / "2.npz", allow_pickle=False) as npz:
        assert npz["detectors"].shape == (2, 6)

    assert sorted(f.name for f in shots_dir.iterdir()) == ["0.npz", "1.npz", "2.npz"]

def test_chunkify_seed_sequence(tmp_path):
    chunks_42 = generate._chunkify(
        tmp_path / "s42", tmp_path / "c42.json", d=3, r=2, p=0.005, shots=12, chunk_size=5
    )
    chunks_43 = generate._chunkify(
        tmp_path / "s43",
        tmp_path / "c43.json",
        d=3,
        r=2,
        p=0.005,
        shots=12,
        chunk_size=5,
        seed=43
    )
    chunks_d5 = generate._chunkify(
        tmp_path / "s_d5", tmp_path / "c_d5.json", d=5, r=2, p=0.005, shots=12, chunk_size=5
    )
    assert len({c["seed"] for c in chunks_42}) == 3
    assert chunks_42[1]["seed"] != chunks_43[0]["seed"]
    assert chunks_42[0]["seed"] != chunks_d5[0]["seed"]
    assert sorted(p.name for p in (tmp_path / "s42").iterdir()) == ["0.npz", "1.npz", "2.npz"]

def test_main_writes_chunks_and_updates_manifest(tmp_path):
    run = RunDir.create(tmp_path, ["generate"])
    generate.main(
        [
            "--run-dir",
            str(run.path),
            "--d",
            "3",
            "--r",
            "2",
            "--p",
            "0.005",
            "--shots",
            "12",
            "--chunk-size",
            "5",
            "--seed",
            "7",
        ]
    )
    assert run.manifest()["stages"]["generate"]["status"] == "done"
    chunks = json.loads((run.path / "chunks.json").read_text(encoding="utf-8"))
    assert [c["shots"] for c in chunks] == [5, 5, 2]
    assert (run.path / "shots" / "0.npz").is_file()
    assert (run.path / "shots" / "2.npz").is_file()
