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
