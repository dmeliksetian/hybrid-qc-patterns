"""Render sbatch scripts and submit them as a dependency chain.

Rendering is pure string work (unit-testable without Slurm); only ``submit_chain``
shells out, and it takes the runner as an argument so tests can fake it.
"""

import shlex
import subprocess
from dataclasses import dataclass, field


class SlurmError(RuntimeError):
    """sbatch failed or printed something unparseable."""


@dataclass
class SbatchJob:
    """Description of one sbatch script, turned into text by :func:`render_script`.

    ``directives`` are extra ``#SBATCH`` options without the prefix, e.g.
    ``["--gres=qpu:1", "--qpu=<name>"]``; site-specific options belong here, not in new
    fields. ``env`` values are shell-quoted. ``setup`` lines and ``command`` are inserted
    verbatim, so quote paths yourself (``shlex.quote``).
    """
    name: str
    command: str
    partition: str = "normal"
    nodes: int = 1
    ntasks: int = 1
    cpus_per_task: int = 1
    mem: str | None = None  # e.g. "16G"
    time: str | None = None  # e.g. "00:30:00"
    output: str | None = None  # may use %j
    error: str | None = None
    # Extra directives without the "#SBATCH " prefix, e.g. "--gres=qpu:1", "--qpu=NAME".
    directives: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    setup: list[str] = field(default_factory=list)  # shell lines run before the command


def render_script(job):
    """Return the text of an sbatch script for ``job``.

    The script runs under ``set -euo pipefail`` so a failing setup line fails the job,
    which is what makes ``--dependency=afterok`` safe to rely on.
    """
    lines = ["#!/bin/bash"]

    def sb(opt):
        lines.append(f"#SBATCH {opt}")

    sb(f"--job-name={job.name}")
    sb(f"--partition={job.partition}")
    sb(f"--nodes={job.nodes}")
    sb(f"--ntasks={job.ntasks}")
    sb(f"--cpus-per-task={job.cpus_per_task}")
    if job.mem:
        sb(f"--mem={job.mem}")
    if job.time:
        sb(f"--time={job.time}")
    if job.output:
        sb(f"--output={job.output}")
    if job.error:
        sb(f"--error={job.error}")
    for d in job.directives:
        sb(d)
    lines += ["", "set -euo pipefail", ""]
    for key, value in job.env.items():
        lines.append(f"export {key}={shlex.quote(value)}")
    lines += job.setup
    lines.append(job.command)
    return "\n".join(lines) + "\n"


def _job_id(stdout):
    # `sbatch --parsable` prints "<jobid>" or "<jobid>;<cluster>".
    jid = stdout.strip().split(";")[0]
    if not jid.isdigit():
        raise SlurmError(f"unexpected sbatch output: {stdout!r}")
    return jid


def submit_chain(scripts, *, run=subprocess.run, sbatch="sbatch", scancel="scancel"):
    """Submit ``scripts`` in order; each starts only if the previous one succeeded.

    Uses ``--dependency=afterok`` plus ``--kill-on-invalid-dep=yes`` so a failed
    stage cancels the rest instead of leaving them pending forever. If a later
    submission fails, the already-submitted jobs are cancelled. Returns job ids as strings.

    ``scripts`` are paths to files already on disk. ``run``, ``sbatch`` and ``scancel``
    exist so tests can inject a fake runner; leave them at their defaults otherwise.
    Raises SlurmError if sbatch exits non-zero.
    """
    ids = []
    for script in scripts:
        cmd = [sbatch, "--parsable"]
        if ids:
            cmd += [f"--dependency=afterok:{ids[-1]}", "--kill-on-invalid-dep=yes"]
        cmd.append(str(script))
        try:
            out = run(cmd, capture_output=True, text=True)
            if out.returncode != 0:
                raise SlurmError(f"sbatch failed for {script}: {out.stderr.strip()}")
            ids.append(_job_id(out.stdout))
        except BaseException:
            if ids:
                run([scancel, *ids], capture_output=True, text=True)
            raise
    return ids
