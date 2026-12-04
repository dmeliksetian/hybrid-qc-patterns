"""Collect stage: check every array task finished, then merge the outputs.

Runs after the array finishes, whatever its tasks did (afterany). ``summarize`` is the only
manifest writer for the chunk stage; it marks the stage failed, raises, and this job exits
non-zero, if any task is failed or missing.

Limit: task ids must be ``0..N-1`` (``--num-tasks N``): the outputs are read as
``out/0.json ... out/N-1.json``. For sparse ids such as ``--array=1-10``, pass the id list to
``summarize`` and read the matching ``out/<id>.json`` files instead of ``range(N)``.
"""

import argparse

from hybrid_patterns.checkpoint import atomic_write_json, read_json
from hybrid_patterns.rundir import RunDir

STAGE = "collect"


def merge(outputs, shape):
    if (
        not isinstance(shape, list)
        or len(shape) != 2
        or any(type(size) is not int or size <= 0 for size in shape)
    ):
        raise ValueError("grid.json shape must contain two positive integers")

    rows, width = shape
    points = [point for output in outputs for point in output["points"]]

    expected_points = rows * width
    if len(points) != expected_points:
        raise ValueError(
            f"Expected {expected_points} sweep points for a {rows} x {width} grid, "
            f"got {len(points)}"
        )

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
        run.summarize("chunk", expected=args.num_tasks)
        grid = read_json(run.path / "grid.json")
        outputs = [read_json(run.path / "out" / f"{i}.json") for i in range(args.num_tasks)]
        atomic_write_json(run.result_path, merge(outputs, grid.get("shape")))


if __name__ == "__main__":
    main()
