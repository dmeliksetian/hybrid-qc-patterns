import numpy as np


def test_decode_corrects_single_errors(tanner, bplsd):
    model = tanner.build_tanner_graph(3, 1)
    probs = np.full(len(model.endpoints), 0.01, dtype=np.float64)
    decod = bplsd.get_decoder(model, probs)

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

    errors, shots = bplsd.decode(decod, model, dets, obs)
    assert shots == 6
    assert errors == 0


def test_decode_counts_logical_errors(tanner, bplsd):
    model = tanner.build_tanner_graph(3, 1)
    probs = np.full(len(model.endpoints), 0.01, dtype=np.float64)
    decod = bplsd.get_decoder(model, probs)

    # Undetectable logical flip (zero syndrome, flipped observable) -> 1 error
    dets = np.array([[0, 0, 0, 0], [0, 0, 0, 0]], dtype=np.uint8)
    obs = np.array([0, 1], dtype=np.uint8)

    errors, shots = bplsd.decode(decod, model, dets, obs)
    assert shots == 2
    assert errors == 1


def test_low_noise_beats_unprotected_qubit(generate, tanner, bplsd):
    d, r, p, shots = 3, 2, 0.002, 5000
    mem = generate._sample_memory(d=d, r=r, p=p, shots=shots, seed=42)
    raw_syn, final_data = generate._to_syndromes(mem, d=d, r=r)
    dets, obs = generate._to_dets_obs(raw_syn, final_data)

    model = tanner.build_tanner_graph(d, r)
    stats = tanner.chunk_stats(dets, model.endpoints)
    probs = tanner.calibrate_from_stats([stats], model)
    decod = bplsd.get_decoder(model, probs)

    errors, n_shots = bplsd.decode(decod, model, dets, obs)
    ler = errors / n_shots
    unprotected = float(obs.mean())

    assert unprotected > 0.0
    assert ler < unprotected
