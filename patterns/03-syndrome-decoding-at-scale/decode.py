"""Decode detector chunks with BP+LSD and write per-chunk JSON results."""

import argparse
import hashlib
from importlib.metadata import version

import numpy as np
from bplsd import DECODER_NAME, DECODER_SETTINGS, decode, get_decoder
from chunks import load_aer_chunk, load_manifest
from tanner import build_tanner_graph

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.provenance import record_task_provenance
from hybrid_patterns.rundir import RunDir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--calib", default="calib.npz")
    parser.add_argument("--chunk-id", type=int, default=None)
    parser.add_argument("--task-id", type=int, default=0)
    parser.add_argument("--num-tasks", type=int, default=1)
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    chunks, d, r, _ = load_manifest(run.path / "chunks.json")
    if args.chunk_id is not None:
        selected = [c for c in chunks if int(c["chunk_id"]) == args.chunk_id]
        if not selected:
            raise ValueError(f"chunk_id {args.chunk_id} not found in chunks.json")
    else:
        selected = chunks[args.task_id :: args.num_tasks]

    model = build_tanner_graph(d, r)
    calib_path = run.path / args.calib
    calib_sha256 = hashlib.sha256(calib_path.read_bytes()).hexdigest()
    probs = np.load(run.path / args.calib)["probs"]
    decod = get_decoder(model, probs)
    ldpc_ver = version("ldpc")
    (run.path / "out").mkdir(parents=True, exist_ok=True)

    for chunk in selected:
        chunk_id = int(chunk["chunk_id"])
        with run.stage("decode", task=chunk_id):
            dets, obs = load_aer_chunk(run.path / "shots" / f"{chunk_id}.npz")
            errors, shots = decode(decod, model, dets, obs)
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
                "calib_sha256": calib_sha256,
            }
            atomic_write_json(run.path / "out" / f"{chunk_id}.json", payload)
            record_task_provenance(
                run.provenance_path,
                "decode",
                chunk_id,
                d=int(chunk["d"]),
                r=int(chunk["r"]),
                p=float(chunk["p"]),
                seed=int(chunk["seed"]),
                shots=shots,
                logical_failures=errors,
                decoder=DECODER_NAME,
                decoder_version=ldpc_ver,
                settings=DECODER_SETTINGS,
                calib_file=args.calib,
                calib_sha256=calib_sha256,
            )

if __name__ == "__main__":
    main()
