from dataclasses import dataclass

import numpy as np
from scipy.sparse import csc_matrix


@dataclass(frozen=True)
class TannerModel:
    H: csc_matrix                     # parity-check matrix, shape (num_det, num_errors)
    obs_vec: np.ndarray               # observable flip mask, shape (num_errors,)
    endpoints: list[tuple[int, int]]  # DEM: error -> (u, v) detector pairs (v == -1 for boundary)


def build_tanner_graph(d: int, r: int) -> TannerModel:
    """Build the space-time Tanner graph for a distance-d, r-round repetition code.

    Constructs the parity-check matrix `H` over `(r + 1) * (d - 1)` detectors
    (`r` syndrome rounds plus final data readout) with space-like data-flip,
    time-like measurement-flip, and mid-cycle CX hook error edges. The logical
    observable tracks flips on data qubit 0 (left boundary).

    Args:
        d: Code distance (number of data qubits, `d >= 2`).
        r: Number of noisy syndrome-measurement rounds (`r >= 1`).

    Returns:
        TannerModel containing sparse `H`, logical `obs_vec`, and `endpoints`.
    """
    num_anc = d - 1
    layers = r + 1
    num_det = layers * num_anc

    rows, cols, data = [], [], []
    endpoints = []
    obs_indices = []

    e_idx = 0
    for layer in range(layers):
        for i in range(num_anc):
            u = layer * num_anc + i

            # Left boundary edge (flips logical observable)
            if i == 0:
                rows.append(u); cols.append(e_idx); data.append(1)
                endpoints.append((u, -1))
                obs_indices.append(e_idx)   # Z_L = Z_0
                e_idx += 1

            # Space-like edge (data qubit flip) or right boundary edge
            rows.append(u); cols.append(e_idx); data.append(1)
            if i < num_anc - 1:
                v = u + 1
                rows.append(v); cols.append(e_idx); data.append(1)
                endpoints.append((u, v))
            else:
                endpoints.append((u, -1))
            e_idx += 1

            # Time-like edge (measurement flip)
            if layer < layers - 1:
                v = (layer + 1) * num_anc + i
                rows.extend([u, v]); cols.extend([e_idx, e_idx]); data.extend([1, 1])
                endpoints.append((u, v))
                e_idx += 1

                # Diagonal space-time edge (mid-cycle CX hook error on data qubit i+1)
                if i < num_anc - 1:
                    v_diag = (layer + 1) * num_anc + (i + 1)
                    rows.extend([u, v_diag]); cols.extend([e_idx, e_idx]); data.extend([1, 1])
                    endpoints.append((u, v_diag))
                    e_idx += 1

    H = csc_matrix((data, (rows, cols)), shape=(num_det, e_idx), dtype=np.uint8)
    obs_vec = np.zeros(e_idx, dtype=np.uint8)
    obs_vec[obs_indices] = 1
    return TannerModel(H, obs_vec, endpoints)
