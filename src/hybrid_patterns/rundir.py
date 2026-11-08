"""Run directory: the contract between chained stages.

    <root>/<run_id>/
        manifest.json     schema version, run_id, per-stage status
        samples.json      written by the sample stage
        provenance.json   one entry per stage
        result.json       written by the postprocess stage
        logs/             Slurm output
"""

import signal
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .checkpoint import atomic_write_json, read_json

SCHEMA_VERSION = 1
STATUSES = ("pending", "running", "done", "failed")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StageTerminated(SystemExit):
    """Raised inside a stage when Slurm sends SIGTERM (timeout or ``scancel``).

    A ``SystemExit`` subclass with exit code ``128 + signum``, so the process exits
    non-zero and ``afterok`` dependents do not start.
    """

    def __init__(self, signum):
        super().__init__(128 + signum)
        self.signum = signum


def _raise_terminated(signum, frame):
    raise StageTerminated(signum)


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
        a UTC timestamp. Also creates ``logs/``: Slurm does not create the
        directory of ``#SBATCH --output``, and the job fails without a log if it is missing.
        Raises FileExistsError if ``<root>/<run_id>`` already exists.
        """
        if run_id is None:
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run = cls(Path(root) / run_id)
        run.path.mkdir(parents=True, exist_ok=False)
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

    @contextmanager
    def stage(self, name):
        """Run a stage body, keeping its manifest status truthful.

        Marks ``running`` on entry and ``done`` on clean exit. On any exception, or on
        SIGTERM (which Python otherwise handles by dying without running any cleanup), marks
        ``failed`` with an ``error`` string and re-raises, so the process exits non-zero and
        ``afterok`` blocks the next stage. The previous SIGTERM handler is restored on exit.
        SIGKILL cannot be caught; a stage killed that way stays ``running``.

        The SIGTERM handler is installed only in the main thread (Python restricts signal
        handlers to it); elsewhere exceptions are still handled.
        """
        previous = None
        try:
            previous = signal.signal(signal.SIGTERM, _raise_terminated)
        except ValueError:  # not the main thread
            pass
        try:
            self.mark(name, "running")
            try:
                yield
            except StageTerminated as exc:
                self.mark(name, "failed", error=f"terminated by signal {exc.signum} (SIGTERM)")
                raise
            except SystemExit as exc:
                if exc.code in (None, 0):
                    self.mark(name, "done")
                else:
                    self.mark(name, "failed", error=f"SystemExit: {exc.code}")
                raise
            except BaseException as exc:
                self.mark(name, "failed", error=f"{type(exc).__name__}: {exc}")
                raise
            else:
                self.mark(name, "done")
        finally:
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)
