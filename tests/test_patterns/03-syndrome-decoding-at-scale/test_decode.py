import importlib.util
from pathlib import Path

import numpy as np
import pytest

PATTERN = Path(__file__).resolve().parents[3] / "patterns" / "03-syndrome-decoding-at-scale"


def _load_decode():
    spec = importlib.util.spec_from_file_location("pattern03_generate", PATTERN / "decode.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

decode = _load_decode()


@pytest.mark.parametrize("d, r", [(2, 1), (3, 1), (5, 4)])
def test_build_tanner_graph(d: int, r: int):
    model = decode._build_tanner_graph(d, r)
    num_anc = d - 1
    num_det = (r + 1) * num_anc
    expected_errors = d * (r + 1) + num_anc * r + (d - 2) * r

    assert model.H.shape == (num_det, expected_errors)
    assert model.obs_vec.shape == (expected_errors,)
    assert len(model.endpoints) == expected_errors
    assert set(model.H.data) == {1}

    # Verify every column of H matches endpoints[e]
    for e, (u, v) in enumerate(model.endpoints):
        col_rows = model.H[:, e].nonzero()[0].tolist()
        expected_rows = [u] if v == -1 else sorted([u, v])
        assert sorted(col_rows) == expected_rows

    # Left-boundary observable: 1 per layer on ancilla 0's boundary edges
    assert int(model.obs_vec.sum()) == r + 1
    for e in np.flatnonzero(model.obs_vec):
        u, v = model.endpoints[e]
        assert v == -1 and u % num_anc == 0

    # Logical operator check: flipping all d data qubits in layer 0
    # gives zero syndrome and flips obs_vec
    layer0_space = [e for e, (u, v) in enumerate(model.endpoints) if u < num_anc and v < num_anc]
    assert len(layer0_space) == d
    logical_err = np.zeros(expected_errors, dtype=np.uint8)
    logical_err[layer0_space] = 1
    assert np.all((model.H @ logical_err) % 2 == 0)
    assert int((logical_err @ model.obs_vec) % 2) == 1


def test_chunk_stats_pooling():
    model = decode._build_tanner_graph(3, 1)
    dets = np.array(
        [
            [0, 0, 0, 0],
            [1, 0, 0, 0],
            [1, 1, 0, 0],
            [0, 1, 0, 1],
        ],
        dtype=np.uint8,
    )

    n_all, sx_all, sxx_all = decode._chunk_stats(dets, model.endpoints)
    n1, sx1, sxx1 = decode._chunk_stats(dets[:2], model.endpoints)
    n2, sx2, sxx2 = decode._chunk_stats(dets[2:], model.endpoints)

    assert n_all == n1 + n2 == 4
    assert np.array_equal(sx_all, sx1 + sx2)
    assert np.allclose(sxx_all, sxx1 + sxx2)
    # Boundary edges (v == -1) must always have sum_xx == 0.0
    for e, (_, v) in enumerate(model.endpoints):
        if v == -1:
            assert sxx_all[e] == 0.0


@pytest.mark.parametrize("d, r", [(2, 1), (3, 1)])
def test_calibrate_from_stats_recovers_planted_probs(d: int, r: int):
    model = decode._build_tanner_graph(d, r)
    rng = np.random.default_rng(42)

    # Distinct probabilities per edge type so mis-indexing fails loudly
    true_probs = np.empty(len(model.endpoints), dtype=np.float64)
    for e, (u, v) in enumerate(model.endpoints):
        if v == -1:
            true_probs[e] = 0.025
        elif abs(v - u) == 1:
            true_probs[e] = 0.015  # space
        elif abs(v - u) == d - 1:
            true_probs[e] = 0.035  # time
        else:
            true_probs[e] = 0.010  # hook

    shots = 80_000
    errs = (rng.random((shots, len(true_probs))) < true_probs).astype(np.uint8)
    dets = ((model.H @ errs.T).T % 2).astype(np.uint8)

    s1 = decode._chunk_stats(dets[:40_000], model.endpoints)
    s2 = decode._chunk_stats(dets[40_000:], model.endpoints)
    est_probs = decode._calibrate_from_stats([s1, s2], model)

    assert est_probs.shape == true_probs.shape
    assert np.allclose(est_probs, true_probs, atol=0.004)


def test_decode_chunk_corrects_single_errors():
    model = decode._build_tanner_graph(3, 1)
    probs = np.full(len(model.endpoints), 0.01, dtype=np.float64)
    decod = decode._get_decoder(model, probs)

    # Shots: no error, q0@t0, q0@t1, q1@t0, anc0 time, D0-D3 hook
    dets = np.array(
        [
            [0, 0, 0, 0],
            [1, 0, 0, 0],
            [0, 0, 1, 0],
            [1, 1, 0, 0],
            [1, 0, 1, 0],
            [1, 0, 0, 1],
        ],
        dtype=np.uint8,
    )
    obs = np.array([0, 1, 1, 0, 0, 0], dtype=np.uint8)

    errors, shots = decode._decode(decod, model, dets, obs)
    assert shots == 6
    assert errors == 0


def test_decode_chunk_counts_logical_errors():
    model = decode._build_tanner_graph(3, 1)
    probs = np.full(len(model.endpoints), 0.01, dtype=np.float64)
    decod = decode._get_decoder(model, probs)

    # Undetectable logical flip (zero syndrome, flipped observable) -> 1 error
    dets = np.array([[0, 0, 0, 0], [0, 0, 0, 0]], dtype=np.uint8)
    obs = np.array([0, 1], dtype=np.uint8)

    errors, shots = decode._decode(decod, model, dets, obs)
    assert shots == 2
    assert errors == 1
