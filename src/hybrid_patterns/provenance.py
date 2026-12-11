"""Record what produced a result: versions, backend, job ids, timestamps."""

import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from .checkpoint import atomic_write_json, read_json
from .rundir import RunDir

PACKAGES = (
    "hybrid-qc-patterns",
    "qiskit",
    "qiskit-aer",
    "qiskit-addon-sqd",
    "qiskit-ibm-runtime",
    "qrmi",
    "numpy",
    "pyscf",
)

# Allowlist, never dump the whole environment: it holds API keys on the testbed
# (e.g. QRMI_IBM_QCS_IAM_APIKEY). Add a name here only if it can never hold a secret.
ENV_KEYS = (
    "SLURM_JOB_ID",
    "SLURM_JOB_NAME",
    "SLURM_JOB_PARTITION",
    "SLURM_JOB_NODELIST",
    "SLURM_ARRAY_JOB_ID",
    "SLURM_ARRAY_TASK_ID",
    "HYBRID_BACKEND",
)


def _version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _git_commit(repo_dir):
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def collect(*, repo_dir=None, **extra):
    """Return a JSON-serializable provenance record. ``extra`` is merged in as-is.

    Records UTC time, Python/platform/host, installed versions of ``PACKAGES``
    (None if absent), the allowlisted environment variables (``ENV_KEYS``, mainly
    ``SLURM_*``), and the git commit of ``repo_dir`` if given and readable. Put
    stage-specific facts (backend name, QPU job id, seed) in ``extra``.
    """
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "hostname": platform.node(),
        "packages": {name: _version(name) for name in PACKAGES},
        "env": {k: os.environ[k] for k in ENV_KEYS if k in os.environ},
        "git_commit": _git_commit(repo_dir) if repo_dir else None,
    }
    record.update(extra)
    return record


def record_stage(path, stage, **extra):
    """Add/replace the ``stage`` entry of the provenance file at ``path``.

    Takes the same arguments as :func:`collect`. Each stage owns its own key, so
    chained stages can append to one file without clobbering each other.
    """
    path = Path(path)
    data = read_json(path) if path.exists() else {}
    data[stage] = collect(**extra)
    atomic_write_json(path, data)
    return data[stage]


def record_task_provenance(path, stage, task_id, **extra):
    """Write and return one array task's provenance record.

    Pass the run's ``provenance_path`` as ``path``. Each task writes to its own
    ``tasks/<stage>/<id>.provenance.json`` file and takes the same extra arguments
    as :func:`collect`.
    """
    run = RunDir(Path(path).parent)
    task_path = run.task_path(stage, task_id).with_suffix(".provenance.json")
    data = collect(**extra)
    atomic_write_json(task_path, data)
    return data
