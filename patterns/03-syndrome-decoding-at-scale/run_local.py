"""Create a run directory and run decoder stages locally, in this environment.

For Slurm use submit.sh instead."""

import argparse
import subprocess
import sys
from pathlib import Path

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent
STAGES = ["generate", "calibrate", "decode"]


def run_local(run):
    """Run the stages in order in this environment; stop at the first failure."""
    for stage in STAGES:
        cmd = [sys.executable, str(HERE / f"{stage}.py"), "--run-dir", str(run.path)]
        subprocess.run(cmd, check=True)
    chunks = read_json(run.path / "chunks.json")
    run.summarize("decode", expected=[int(c["chunk_id"]) for c in chunks])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, help="parent directory for run directories")
    args = p.parse_args(argv)

    run = RunDir.create(args.root, STAGES)
    run_local(run)
    print("run dir:", run.path)


if __name__ == "__main__":
    main()
