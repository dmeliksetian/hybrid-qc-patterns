"""Stage 2: read the samples and compute simple statistics. No quantum resources needed."""

import argparse

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

STAGE = "postprocess"


def analyze(samples):
    counts, shots, n = samples["counts"], samples["shots"], samples["num_qubits"]
    ghz_weight = (counts.get("0" * n, 0) + counts.get("1" * n, 0)) / shots
    # <Z...Z> = mean of (-1)**popcount over the samples
    parity = sum(c * (-1) ** bs.count("1") for bs, c in counts.items()) / shots
    return {"ghz_weight": ghz_weight, "parity_expectation": parity, "shots": shots}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", required=True)
    args = p.parse_args(argv)

    run = RunDir(args.run_dir)
    run.mark(STAGE, "running")
    try:
        atomic_write_json(run.result_path, analyze(read_json(run.samples_path)))
        record_stage(run.provenance_path, STAGE)
    except BaseException as exc:
        run.mark(STAGE, "failed", error=f"{type(exc).__name__}: {exc}")
        raise
    run.mark(STAGE, "done")


if __name__ == "__main__":
    main()
