"""Collect stage: check every array task finished, then merge the outputs.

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
    points = [point for output in outputs for point in output["points"]]

    width = 4
    if len(points) != width * width:
        raise ValueError("Expected 16 sweep points for a 4 x 4 grid")

    grid = [points[start : start + width] for start in range(0, len(points), width)]
    best_point = min(points, key=lambda point: point["objective"])

    return {"grid": grid, "best_point": best_point}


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
