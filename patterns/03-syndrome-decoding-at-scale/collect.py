"""Aggregate per-chunk decoded results into summary.json."""

import argparse
import json
from importlib.metadata import version

from bplsd import DECODER_NAME, DECODER_SETTINGS
from chunks import load_manifest

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--summary", default="summary.json")
    args = parser.parse_args(argv)

    run = RunDir(args.run_dir)
    _, d, r, p = load_manifest(run.path)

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

if __name__ == "__main__":
    main()
