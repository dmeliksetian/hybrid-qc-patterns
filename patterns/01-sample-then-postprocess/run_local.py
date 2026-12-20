"""
Create a run directory and run the SQD sample and post-process stages locally.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent
STAGES = ["sample", "postprocess"]


def run_local(
    run: RunDir,
    sample_args: list[str] | None = None,
    postprocess_args: list[str] | None = None,
) -> None:
    """
    Run `sample` then `postprocess` in order in the current environment.
    """
    sample_cmd = [
        sys.executable,
        str(HERE / "sample.py"),
        "--run-dir",
        str(run.path),
        *(sample_args or []),
    ]
    subprocess.run(sample_cmd, check=True)

    post_cmd = [
        sys.executable,
        str(HERE / "postprocess.py"),
        "--run-dir",
        str(run.path),
        *(postprocess_args or []),
    ]
    subprocess.run(post_cmd, check=True)


def main(argv: list[str] | None = None) -> None:
    """
    Parse CLI flags and execute a local Pattern 1 SQD run.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="parent directory for run directories")
    parser.add_argument(
        "--sample-arg",
        action="append",
        default=[],
        help="repeatable argument forwarded to sample.py",
    )
    parser.add_argument(
        "--postprocess-arg",
        action="append",
        default=[],
        help="repeatable argument forwarded to postprocess.py",
    )
    args = parser.parse_args(argv)

    run = RunDir.create(args.root, STAGES)
    run_local(run, sample_args=args.sample_arg, postprocess_args=args.postprocess_arg)
    print("run dir:", run.path)


if __name__ == "__main__":
    main()