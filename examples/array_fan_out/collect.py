"""Collect stage: check every array task finished, then merge the counts.

Runs after the array finishes, whatever its tasks did (afterany). ``summarize`` is the only
manifest writer for the fanout stage; it marks the stage failed, raises, and this job exits
non-zero, if any task is failed or missing.

Limit: task ids must be ``0..N-1`` (``--num-tasks N``): the outputs are read as
``out/0.json ... out/N-1.json``. For sparse ids such as ``--array=1-10``, pass the id list to
``summarize`` and read the matching ``out/<id>.json`` files instead of ``range(N)``.
"""

import argparse

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

STAGE = "collect"


def merge(outputs):
    counts, shots = {}, 0
    for out in outputs:
        shots += out["shots"]
        for bitstring, c in out["counts"].items():
            counts[bitstring] = counts.get(bitstring, 0) + c
    n = len(next(iter(counts)))
    weight = (counts.get("0" * n, 0) + counts.get("1" * n, 0)) / shots
    return {"tasks": len(outputs), "shots": shots, "ghz_weight": weight, "counts": counts}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--num-tasks", type=int, required=True)
    args = p.parse_args(argv)

    run = RunDir(args.run_dir)
    with run.stage(STAGE):
        run.summarize("fanout", expected=args.num_tasks)
        outputs = [read_json(run.path / "out" / f"{i}.json") for i in range(args.num_tasks)]
        atomic_write_json(run.result_path, merge(outputs))


if __name__ == "__main__":
    main()
