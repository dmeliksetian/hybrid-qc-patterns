"""Write a two-angle QAOA sweep and run its worker chunks without Slurm."""

import argparse
import subprocess
import sys
from itertools import product
from math import ceil, pi
from pathlib import Path

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent

STAGE = "chunk"

def sweep_points():
    gamma_values = [i * pi / 4 for i in range(4)]
    beta_values = [i * pi / 16 for i in range(4)]
    
    points = list(product(gamma_values, beta_values))

    return points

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
        subprocess.run(cmd, check=False)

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

    points = sweep_points()
    num_tasks = ceil(len(points) / args.chunk_size)

    run = RunDir.create(args.root.resolve(), [STAGE, "collect"])
    atomic_write_json(run.path / "grid.json", {"chunk_size": args.chunk_size, "points": points})

    run_local(run, num_tasks, args.shots)


if __name__ == "__main__":
    main()
