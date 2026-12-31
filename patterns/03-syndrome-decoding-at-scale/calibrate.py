"""Calibrate space-time edge probabilities from simulated/QPU detector chunks."""

import argparse

import numpy as np
from chunks import load_aer_chunk, load_manifest
from tanner import build_tanner_graph, calibrate_from_stats, chunk_stats

from hybrid_patterns.rundir import RunDir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--max-chunks", type=int, default=20)
    parser.add_argument("--calib", default="calib.npz")
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    chunks, d, r, _ = load_manifest(run.path / "chunks.json")
    model = build_tanner_graph(d, r)

    with run.stage("calibrate"):
        stats_list = []
        for c in chunks[: args.max_chunks]:
            dets, _ = load_aer_chunk(run.path / "shots" / f"{c['chunk_id']}.npz")
            stats_list.append(chunk_stats(dets, model.endpoints))
        probs = calibrate_from_stats(stats_list, model)
        np.savez(run.path / args.calib, probs=probs)

if __name__ == "__main__":
    main()
