"""Record what produced a result: versions, backend, job ids, timestamps."""

import os
import platform
import subprocess
import sys
from collections.abc import Mapping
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
    "HYBRID_GIT_COMMIT",
    "HYBRID_GIT_DIRTY",
)


def _version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _default_repo_dir() -> Path | None:
    """Best-effort repo root containing this package (for local runs)."""
    here = Path(__file__).resolve()
    for parent in (here.parent, *here.parents):
        if (parent / ".git").exists():
            return parent
    return None


def _run_git(repo_dir: Path, *args: str) -> tuple[str | None, str | None]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"git exited {proc.returncode}").strip()
        return None, err
    return proc.stdout.strip(), None


def _git_state(repo_dir=None) -> tuple[str | None, bool | None, str | None]:
    """Return (commit, dirty, error). Prefers HYBRID_GIT_COMMIT / HYBRID_GIT_DIRTY."""
    env_commit = os.environ.get("HYBRID_GIT_COMMIT", "").strip()
    env_dirty_raw = os.environ.get("HYBRID_GIT_DIRTY", "").strip().lower()
    if env_commit:
        dirty: bool | None
        if env_dirty_raw in {"1", "true", "yes", "dirty"}:
            dirty = True
        elif env_dirty_raw in {"0", "false", "no", "clean"}:
            dirty = False
        else:
            dirty = None
        return env_commit, dirty, None

    target_dir = Path(repo_dir) if repo_dir else _default_repo_dir()
    if target_dir is None:
        return None, None, "not a git repository (no .git ancestor found)"

    commit, err = _run_git(target_dir, "rev-parse", "HEAD")
    if err or not commit:
        return None, None, err or "empty git rev-parse HEAD output"

    status_out, status_err = _run_git(target_dir, "status", "--porcelain")
    if status_err:
        return commit, None, f"git status failed: {status_err}"

    return commit, bool(status_out), None


def collect(*, repo_dir=None, **extra):
    """Return a JSON-serializable provenance record. ``extra`` is merged in as-is.

    Records UTC time, Python/platform/host, installed versions of ``PACKAGES``
    (None if absent), the allowlisted environment variables (``ENV_KEYS``, mainly
    ``SLURM_*``), and the git commit of ``repo_dir`` if given and readable. Put
    stage-specific facts (backend name, QPU job id, seed) in ``extra``.
    """
    git_commit, git_dirty, git_error = _git_state(repo_dir)
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "hostname": platform.node(),
        "packages": {name: _version(name) for name in PACKAGES},
        "env": {k: os.environ[k] for k in ENV_KEYS if k in os.environ},
        "git_commit": git_commit,
        "git_dirty": git_dirty,
        "git_error": git_error,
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


def qpu_account_info(resource) -> dict[str, str | None]:
    """Return QRMI account/batch metadata for a hardware resource.

    Reads ``<resource_id>_QRMI_IBM_QCS_SERVICE_CRN`` explicitly from the
    environment (intentionally excluded from ``ENV_KEYS``) and safely reads
    ``session_id`` from ``resource.metadata()``.
    """
    resource_id: str | None = None
    get_resource_id = getattr(resource, "resource_id", None)
    if callable(get_resource_id):
        try:
            raw_id = get_resource_id()
            if raw_id is not None:
                resource_id = str(raw_id).strip() or None
        except Exception:
            resource_id = None

    service_crn: str | None = None
    if resource_id:
        raw_crn = os.environ.get(f"{resource_id}_QRMI_IBM_QCS_SERVICE_CRN")
        if raw_crn is not None:
            service_crn = raw_crn.strip() or None

    session_id: str | None = None
    get_metadata = getattr(resource, "metadata", None)
    if callable(get_metadata):
        try:
            meta = get_metadata()
            if isinstance(meta, Mapping):
                raw_session = meta.get("session_id")
                if raw_session is not None:
                    session_id = str(raw_session).strip() or None
        except Exception:
            session_id = None

    return {
        "service_crn": service_crn,
        "session_id": session_id,
    }
