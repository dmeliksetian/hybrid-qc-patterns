"""Create a run directory and run the two stages, locally or as a Slurm chain."""

import argparse
import shlex
import subprocess
import sys
from pathlib import Path

from hybrid_patterns.rundir import RunDir
from hybrid_patterns.slurm import SbatchJob, render_script, submit_chain

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
STAGES = ["sample", "postprocess"]


def run_local(run):
    """Run the stages in order in this environment; stop at the first failure."""
    for stage in STAGES:
        cmd = [sys.executable, str(HERE / f"{stage}.py"), "--run-dir", str(run.path)]
        subprocess.run(cmd, check=True)


def run_slurm(run, partition, runner=subprocess.run):
    scripts = []
    for stage in STAGES:
        job = SbatchJob(
            name=f"tsc-{stage}",
            partition=partition,
            command=f"python -u {shlex.quote(str(HERE / f'{stage}.py'))} "
            f"--run-dir {shlex.quote(str(run.path))}",
            output=f"{run.logs_dir}/%j-{stage}.out",
            # hybrid_patterns is not installed on the testbed's /shared/pyenv
            setup=[f"export PYTHONPATH={shlex.quote(str(SRC))}:${{PYTHONPATH:-}}"],
        )
        path = run.scripts_dir / f"{stage}.sbatch"
        path.write_text(render_script(job))
        scripts.append(path)
    return submit_chain(scripts, run=runner)  # postprocess starts only if sample succeeded


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, help="parent directory for run directories")
    p.add_argument("--slurm", action="store_true", help="submit with sbatch (default: local)")
    p.add_argument("--partition", default="normal")
    args = p.parse_args(argv)

    run = RunDir.create(args.root, STAGES)
    if args.slurm:
        print("run dir:", run.path, "job ids:", run_slurm(run, args.partition))
    else:
        run_local(run)
        print("run dir:", run.path)


if __name__ == "__main__":
    main()
