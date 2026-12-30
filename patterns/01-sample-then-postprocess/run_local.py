"""
Create a run directory and run the SQD sample and post-process stages locally, 
optionally using SQD fan-out.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from sqd_fanout import (
    DEFAULT_SQD_SEED,
    fanout_stage_names,
    prepare_iteration,
    reduce_iteration,
    run_batch_task,
    write_sqd_config,
)

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

HERE = Path(__file__).resolve().parent
STAGES = ["sample", "postprocess"]


def _set_pending_stages(run: RunDir, stages: list[str]) -> None:
    """Initialize `manifest.json` stage entries as pending for fan-out runs."""
    manifest_path = run.manifest_path
    manifest = read_json(manifest_path)
    existing = manifest.get("stages", {})
    updated = {name: existing.get(name, {"status": "pending"}) for name in stages}
    for name in stages:
        updated.setdefault(name, {"status": "pending"})
    manifest["stages"] = updated
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def run_local(
    run: RunDir,
    sample_args: list[str] | None = None,
    postprocess_args: list[str] | None = None,
    fanout: bool = False, 
    num_iterations: int = 3, 
    num_batches: int = 1, 
    samples_per_batch: int = 64, 
    max_davidson_cycles: int = 100, 
    sqd_seed: int = DEFAULT_SQD_SEED
) -> None:
    """
    Run `sample` then `postprocess` locally (single-job or fan-out).
    """
    sample_cmd = [
        sys.executable,
        str(HERE / "sample.py"),
        "--run-dir",
        str(run.path),
        *(sample_args or []),
    ]
    subprocess.run(sample_cmd, check=True)

    if not fanout:
        post_cmd = [
            sys.executable,
            str(HERE / "postprocess.py"),
            "--run-dir",
            str(run.path),
            "--num-iterations",
            str(num_iterations),
            "--num-batches",
            str(num_batches),
            "--samples-per-batch",
            str(samples_per_batch),
            "--max-davidson-cycles",
            str(max_davidson_cycles),
            "--seed",
            str(sqd_seed),
            *(postprocess_args or []),
        ]
        subprocess.run(post_cmd, check=True)
        return

    write_sqd_config(
        run,
        num_iterations=num_iterations,
        num_batches=num_batches,
        samples_per_batch=samples_per_batch,
        max_davidson_cycles=max_davidson_cycles,
        sqd_seed=sqd_seed,
    )
    _set_pending_stages(run, ["sample", *fanout_stage_names(num_iterations)])

    for iteration in range(1, num_iterations + 1):
        if iteration == 1:
            with run.stage("iter-1-prepare"):
                prepare_iteration(run, 1)
        for batch_idx in range(num_batches):
            run_batch_task(run, iteration, batch_idx)
        reduce_iteration(run, iteration)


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
    parser.add_argument("--fanout", action="store_true", help="run SQD fan-out path")
    parser.add_argument("--num-iterations", type=int, default=3)
    parser.add_argument("--num-batches", type=int, default=1)
    parser.add_argument("--samples-per-batch", type=int, default=64)
    parser.add_argument("--max-davidson-cycles", type=int, default=100)
    parser.add_argument("--sqd-seed", type=int, default=DEFAULT_SQD_SEED)
    args = parser.parse_args(argv)

    stages = (
        ["sample", *fanout_stage_names(args.num_iterations)]
        if args.fanout
        else STAGES
    )
    run = RunDir.create(args.root, stages)
    run_local(
        run,
        sample_args=args.sample_arg,
        postprocess_args=args.postprocess_arg,
        fanout=args.fanout,
        num_iterations=args.num_iterations,
        num_batches=args.num_batches,
        samples_per_batch=args.samples_per_batch,
        max_davidson_cycles=args.max_davidson_cycles,
        sqd_seed=args.sqd_seed,
    )
    print("run dir:", run.path)


if __name__ == "__main__":
    main()