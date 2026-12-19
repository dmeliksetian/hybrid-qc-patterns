import argparse
import json
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
from ldpc import BpLsdDecoder
from scipy.sparse import csc_matrix

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

STAGE = "decode"
DECODER_NAME = "BpLsdDecoder"
DECODER_SETTINGS = {
    "max_iter": 30,
    "bp_method": "minimum_sum",
    "ms_scaling_factor": 0.625,
    "schedule": "serial",
    "random_schedule_seed": 0,
    "lsd_order": 0,
    "lsd_method": "LSD_0",
}


@dataclass(frozen=True)
class TannerModel:
    H: csc_matrix                     # parity-check matrix, shape (num_det, num_errors)
    obs_vec: np.ndarray               # observable flip mask, shape (num_errors,)
    endpoints: list[tuple[int, int]]  # DEM: error -> (u, v) detector pairs (v == -1 for boundary)


def _build_tanner_graph(d: int, r: int) -> TannerModel:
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
                rows.append(u)
                cols.append(e_idx)
                data.append(1)
                endpoints.append((u, -1))
                obs_indices.append(e_idx)   # Z_L = Z_0
                e_idx += 1

            # Space-like edge (data qubit flip) or right boundary edge
            rows.append(u)
            cols.append(e_idx)
            data.append(1)
            if i < num_anc - 1:
                v = u + 1
                rows.append(v)
                cols.append(e_idx)
                data.append(1)
                endpoints.append((u, v))
            else:
                endpoints.append((u, -1))
            e_idx += 1

            # Time-like edge (measurement flip)
            if layer < layers - 1:
                v = (layer + 1) * num_anc + i
                rows.extend([u, v])
                cols.extend([e_idx, e_idx])
                data.extend([1, 1])
                endpoints.append((u, v))
                e_idx += 1

                # Diagonal space-time edge (mid-cycle CX hook error on data qubit i+1)
                if i < num_anc - 1:
                    v_diag = (layer + 1) * num_anc + (i + 1)
                    rows.extend([u, v_diag])
                    cols.extend([e_idx, e_idx])
                    data.extend([1, 1])
                    endpoints.append((u, v_diag))
                    e_idx += 1

    H = csc_matrix((data, (rows, cols)), shape=(num_det, e_idx), dtype=np.uint8)
    obs_vec = np.zeros(e_idx, dtype=np.uint8)
    obs_vec[obs_indices] = 1
    return TannerModel(H, obs_vec, endpoints)


def _chunk_stats(
    dets: np.ndarray, endpoints: list[tuple[int, int]]
) -> tuple[int, np.ndarray, np.ndarray]:
    """Compute sufficient spin-correlation statistics for one detector chunk.

    Converts binary detectors into `x = 1 - 2 * dets` (`+1` / `-1`) and accumulates
    the sums needed to calibrate edge error rates across multiple chunks.

    Returns:
        Tuple `(num_shots, sum_x, sum_xx)` where `sum_x` has shape `(num_det,)`
        and `sum_xx` has shape `(num_errors,)` (`0.0` on boundary edges).
    """
    x = 1.0 - 2.0 * dets.astype(np.float64)     # 0 -> +1, 1 -> -1
    sum_x = x.sum(axis=0)
    sum_xx = np.array(
        [np.dot(x[:, u], x[:, v]) if v != -1 else 0.0 for u, v in endpoints],
        dtype=np.float64,
    )
    return len(dets), sum_x, sum_xx


def _calibrate_from_stats(
    stats_list: list[tuple[int, np.ndarray, np.ndarray]],
    model: TannerModel,
    p_min: float = 1e-6,
    p_max: float = 0.49,
) -> np.ndarray:
    """Estimate per-edge error probabilities from pooled `chunk_stats` outputs.

    Pools shot counts and spin sums across chunks, solves
    `(1 - 2 * p_uv)^2 = <x_u><x_v> / <x_u x_v>` for internal edges, and recovers
    boundary-edge probabilities from the remaining `<x_u>` factor.

    Returns:
        Array of calibrated error probabilities of shape `(num_errors,)`, clipped
        to `[p_min, p_max]`.
    """
    total_shots = sum(s[0] for s in stats_list)
    mean_x = sum(s[1] for s in stats_list) / total_shots
    mean_xx = sum(s[2] for s in stats_list) / total_shots

    num_det = model.H.shape[0]
    c_edges = np.ones(len(model.endpoints), dtype=np.float64)
    prod_c_internal = np.ones(num_det, dtype=np.float64)
    bnd_edges_at_u = [[] for _ in range(num_det)]

    for e_idx, (u, v) in enumerate(model.endpoints):
        if v == -1:
            bnd_edges_at_u[u].append(e_idx)
            continue
        ratio = (mean_x[u] * mean_x[v]) / max(mean_xx[e_idx], 1e-9)
        c_uv = np.sqrt(np.clip(ratio, 1e-6, 1.0))
        c_edges[e_idx] = c_uv
        prod_c_internal[u] *= c_uv
        prod_c_internal[v] *= c_uv

    for u, b_list in enumerate(bnd_edges_at_u):
        if not b_list:
            continue
        c_bnd_total = np.clip(mean_x[u] / max(prod_c_internal[u], 1e-6), 1e-6, 1.0)
        c_each = c_bnd_total ** (1.0 / len(b_list))
        for e_idx in b_list:
            c_edges[e_idx] = c_each

    return np.clip(0.5 * (1.0 - c_edges), p_min, p_max)


def _get_decoder(model: TannerModel, base_probs: np.ndarray) -> BpLsdDecoder:
    return BpLsdDecoder(model.H, error_channel=base_probs, **DECODER_SETTINGS)


def _decode(
    bplsd: BpLsdDecoder,
    model: TannerModel,
    dets: np.ndarray,
    observables: np.ndarray,
) -> tuple[int, int]:
    """Decode detector shots with BP(minsum)+LSD and return `(errors, shots)`."""
    shots = len(dets)
    preds = np.empty(shots, dtype=np.uint8)
    for idx in range(shots):
        e_hat = bplsd.decode(dets[idx])
        preds[idx] = int((e_hat @ model.obs_vec) & 1)

    errors = int(np.sum(preds != observables))
    return errors, shots


def _load_manifest(run: RunDir):
    with open(run.path / "chunks.json", "r", encoding="utf-8") as f:
        chunks = json.load(f)
    d, r, p = int(chunks[0]["d"]), int(chunks[0]["r"]), float(chunks[0]["p"])
    for c in chunks:
        if (int(c["d"]), int(c["r"]), float(c["p"])) != (d, r, p):
            raise ValueError(f"Mixed config in chunks.json: expected {(d, r, p)}, got {c}")
    return chunks, d, r, p


def _load_aer_chunk(path: Path):
    with np.load(path) as data:
        return data["detectors"], data["observables"]


def _decode_chunk(
    run: RunDir,
    decod: BpLsdDecoder,
    model: TannerModel,
    chunk: dict,
    ldpc_ver: str,
) -> tuple[int, int]:
    """Decode chunk `i` and atomically write `out/{i}.json`."""
    chunk_id = int(chunk["chunk_id"])
    with run.stage(STAGE, task=chunk_id):
        dets, obs = _load_aer_chunk(run.path / "shots" / f"{chunk_id}.npz")
        errors, shots = _decode(decod, model, dets, obs)

        payload = {
            "chunk_id": chunk_id,
            "d": int(chunk["d"]),
            "r": int(chunk["r"]),
            "p": float(chunk["p"]),
            "seed": int(chunk["seed"]),
            "shots": shots,
            "logical_failures": errors,
            "ler": errors / shots,
            "decoder": DECODER_NAME,
            "decoder_package": "ldpc",
            "decoder_version": ldpc_ver,
            "settings": DECODER_SETTINGS,
        }
        atomic_write_json(run.path / "out" / f"{chunk_id}.json", payload)
    return errors, shots


def cmd_calibrate(args: argparse.Namespace, run: RunDir) -> None:
    chunks, d, r, _ = _load_manifest(run)
    model = _build_tanner_graph(d, r)

    with run.stage("calibrate"):
        stats_list = []
        for c in chunks[: args.max_chunks]:
            dets, _ = _load_aer_chunk(run.path / "shots" / f"{c['chunk_id']}.npz")
            stats_list.append(_chunk_stats(dets, model.endpoints))
        probs = _calibrate_from_stats(stats_list, model)
        np.savez(run.path / args.calib, probs=probs)


def cmd_decode(args: argparse.Namespace, run: RunDir) -> None:
    chunks, d, r, _ = _load_manifest(run)
    if args.chunk_id is not None:
        selected = [c for c in chunks if int(c["chunk_id"]) == args.chunk_id]
        if not selected:
            raise ValueError(f"chunk_id {args.chunk_id} not found in chunks.json")
    else:
        selected = chunks[args.task_id :: args.num_tasks]

    model = _build_tanner_graph(d, r)
    probs = np.load(run.path / args.calib)["probs"]
    decod = _get_decoder(model, probs)
    ldpc_ver = version("ldpc")
    (run.path / "out").mkdir(parents=True, exist_ok=True)

    for chunk in selected:
        _decode_chunk(run, decod, model, chunk, ldpc_ver)


def cmd_collect(args: argparse.Namespace, run: RunDir) -> None:
    _, d, r, p = _load_manifest(run)
    with run.stage("collect"):
        files = sorted((run.path / "out").glob("*.json"))
        if not files:
            raise FileNotFoundError(f"No chunk outputs in {run.path / 'out'}")

        total_err, total_shots = 0, 0
        for fp in files:
            with open(fp, "r", encoding="utf-8") as f:
                res = json.load(f)
            total_err += int(res["logical_failures"])
            total_shots += int(res["shots"])

        ler = total_err / total_shots
        summary = {
            "d": d,
            "r": r,
            "p": p,
            "shots": total_shots,
            "logical_failures": total_err,
            "ler": ler,
            "decoder": DECODER_NAME,
            "decoder_version": version("ldpc"),
            "settings": DECODER_SETTINGS,
        }
        atomic_write_json(run.path / args.summary, summary)
        print(f"d={d} r={r} p={p} errors={total_err}/{total_shots} ler={ler:.6f}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument(
        "--mode",
        choices=["all", "calibrate", "decode", "collect"],
        default="all",
    )
    parser.add_argument("--calib", default="calib.npz")
    parser.add_argument("--max-chunks", type=int, default=20)
    parser.add_argument("--chunk-id", type=int, default=None)
    parser.add_argument("--task-id", type=int, default=0)
    parser.add_argument("--num-tasks", type=int, default=1)
    parser.add_argument("--summary", default="summary.json")
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    if args.mode in ("all", "calibrate"):
        cmd_calibrate(args, run)
    if args.mode in ("all", "decode"):
        cmd_decode(args, run)
    if args.mode in ("all", "collect"):
        cmd_collect(args, run)

if __name__ == "__main__":
    main()
