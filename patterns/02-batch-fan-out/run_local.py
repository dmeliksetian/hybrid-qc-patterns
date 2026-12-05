"""Write a two-angle QAOA sweep and run its worker chunks without Slurm."""

import argparse
import subprocess
import sys
from math import ceil
from pathlib import Path

from sweep import STAGE, sweep_grid

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent


def run_local(run, num_tasks, shots):
    """Run each worker chunk in order, then collect the results."""
    for task in range(num_tasks):
        cmd = [
            sys.executable,
            str(HERE / "work.py"),
            "--run-dir",
            str(run.path),
            "--task",
            str(task),
            "--shots",
            str(shots),
        ]
        worker = subprocess.run(cmd, check=False)
        if worker.returncode:
            print(f"Worker task {task} failed with exit code {worker.returncode}.", file=sys.stderr)

    cmd = [
        sys.executable,
        str(HERE / "collect.py"),
        "--run-dir",
        str(run.path),
        "--num-tasks",
        str(num_tasks),
    ]
    subprocess.run(cmd, check=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path, help="Parent directory for run directories")
    p.add_argument("--shots", type=int, default=256)
    p.add_argument("--chunk-size", type=int, default=5)
    args = p.parse_args(argv)
    if args.shots <= 0:
        p.error("--shots must be a positive integer")
    if args.chunk_size <= 0:
        p.error("--chunk-size must be a positive integer")

    grid = sweep_grid(args.chunk_size)
    num_tasks = ceil(len(grid["points"]) / args.chunk_size)

    run = RunDir.create(args.root.resolve(), [STAGE, "collect"])
    atomic_write_json(run.path / "grid.json", grid)

    print(f"run dir: {run.path}", flush=True)
    try:
        run_local(run, num_tasks, args.shots)
    except subprocess.CalledProcessError as exc:
        p.exit(
            exc.returncode,
            f"Collect failed with exit code {exc.returncode}. See {run.path / 'manifest.json'}.\n",
        )


if __name__ == "__main__":
    main()
