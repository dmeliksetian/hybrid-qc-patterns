"""Run directory: the contract between chained stages.

    <root>/<run_id>/
        manifest.json     schema version, run_id, per-stage status
        samples.json      written by the sample stage
        provenance.json   one entry per stage
        result.json       written by the postprocess stage
        scripts/ logs/    rendered sbatch scripts and Slurm output
"""

from datetime import datetime, timezone
from pathlib import Path

from .checkpoint import atomic_write_json, read_json

SCHEMA_VERSION = 1
STATUSES = ("pending", "running", "done", "failed")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunDir:
    """Handle to one run directory; the only thing chained jobs need to agree on.

    Create it once at submit time with :meth:`create`, then pass ``run_dir.path`` to
    every stage, which wraps it again with ``RunDir(path)``. Stages read their input and
    write their output through the path properties, and report progress with :meth:`mark`.
    The directory must be on a filesystem visible to every node the stages run on.
    """

    def __init__(self, path):
        self.path = Path(path)

    @classmethod
    def create(cls, root, stages, run_id=None):
        """Make a new run directory; refuse to reuse an existing one.

        ``stages`` are the stage names, all starting as ``pending``. ``run_id`` defaults to
        a UTC timestamp. Also creates ``scripts/`` and ``logs/``: Slurm does not create the
        directory of ``#SBATCH --output``, and the job fails without a log if it is missing.
        Raises FileExistsError if ``<root>/<run_id>`` already exists.
        """
        if run_id is None:
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run = cls(Path(root) / run_id)
        run.path.mkdir(parents=True, exist_ok=False)
        (run.path / "scripts").mkdir()
        (run.path / "logs").mkdir()
        atomic_write_json(
            run.manifest_path,
            {
                "schema_version": SCHEMA_VERSION,
                "run_id": run_id,
                "created_utc": _now(),
                "stages": {s: {"status": "pending"} for s in stages},
            },
        )
        return run

    @property
    def run_id(self):
        return self.path.name

    @property
    def manifest_path(self):
        return self.path / "manifest.json"

    @property
    def samples_path(self):
        return self.path / "samples.json"

    @property
    def provenance_path(self):
        return self.path / "provenance.json"

    @property
    def result_path(self):
        return self.path / "result.json"

    @property
    def scripts_dir(self):
        return self.path / "scripts"

    @property
    def logs_dir(self):
        return self.path / "logs"

    def manifest(self):
        """Return the parsed manifest.json."""
        return read_json(self.manifest_path)

    def mark(self, stage, status, **info):
        """Set a stage's status and stamp ``<status>_utc``; ``info`` is stored alongside.

        Statuses: pending, running, done, failed. A stage should mark itself ``running``
        first, ``done`` last, and ``failed`` (with ``error=...``) before re-raising, so the
        manifest tells you where a chain stopped.
        """
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        manifest = self.manifest()
        entry = manifest["stages"].setdefault(stage, {})
        entry["status"] = status
        entry[f"{status}_utc"] = _now()
        entry.update(info)
        atomic_write_json(self.manifest_path, manifest)
