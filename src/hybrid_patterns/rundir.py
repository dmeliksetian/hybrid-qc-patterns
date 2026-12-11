"""Run directory: the contract between chained stages.

    <root>/<run_id>/
        manifest.json     schema version, run_id, per-stage status
        samples.json      written by the sample stage
        provenance.json   one entry per stage (array tasks merged under [stage]["tasks"])
        result.json       written by the postprocess stage
        tasks/<stage>/<task>.json   per-task status of a job-array stage (one writer each)
        tasks/<stage>/<task>.provenance.json   optional per-task provenance, merged by summarize
        logs/             Slurm output

Command line, for shell scripts that submit chained jobs::

    python -m hybrid_patterns.rundir new ROOT STAGE [STAGE ...] [--run-id ID]

creates a run directory under ROOT (like :meth:`RunDir.create`) and prints its path.
"""

import argparse
import signal
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .checkpoint import atomic_write_json, read_json

SCHEMA_VERSION = 1
STATUSES = ("pending", "running", "done", "failed")


def _check_status(status):
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")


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

        This rewrites the whole manifest, so it must have a single writer at a time. Do not
        call it from parallel job-array tasks: use :meth:`mark_task` (or ``stage(...,
        task=...)``), which writes a per-task file, and :meth:`summarize` afterwards.
        """
        _check_status(status)
        manifest = self.manifest()
        entry = manifest["stages"].setdefault(stage, {})
        entry["status"] = status
        entry[f"{status}_utc"] = _now()
        entry.update(info)
        atomic_write_json(self.manifest_path, manifest)

    # --- job-array tasks: one status file per task, never a shared writer ---------------

    def _task_dir(self, stage):
        if (
            not isinstance(stage, str)
            or stage in ("", ".", "..")
            or any(c in stage for c in "/\\\0")
        ):
            raise ValueError(f"invalid stage name for task files: {stage!r}")
        return self.path / "tasks" / stage

    def task_path(self, stage, task):
        """Path of the status file for one array task of ``stage``.

        ``task`` must be a non-negative integer or a string of ASCII digits (job-array ids
        are digits); it is normalized, so ``"007"`` and ``7`` are the same task. ``stage``
        must be a plain name without path separators. Anything else raises ValueError, so
        no caller can write outside ``tasks/<stage>/``.
        """
        if isinstance(task, bool) or not (
            (isinstance(task, int) and task >= 0)
            or (isinstance(task, str) and task.isascii() and task.isdigit())
        ):
            raise ValueError(f"task id must be a non-negative integer, got {task!r}")
        return self._task_dir(stage) / f"{int(task)}.json"

    def mark_task(self, stage, task, status, **info):
        """Set one array task's status in ``tasks/<stage>/<task>.json``.

        Safe to call concurrently from different tasks: each task owns its file and the
        write is an atomic rename, so no lock is needed. ``manifest.json`` is not touched.
        A requeued task simply overwrites its own file.
        """
        _check_status(status)
        entry = {"status": status, f"{status}_utc": _now(), **info}
        atomic_write_json(self.task_path(stage, task), entry)

    def tasks(self, stage):
        """Return ``{task_id: entry}`` for the task status files of ``stage`` (ids are strings).

        Reads only ``<id>.json`` status files and ignores sidecars such as
        ``<id>.provenance.json``. Meant for live progress: it depends on a directory listing,
        which can lag on a shared mount, so a finished task may be briefly absent.
        :meth:`summarize` does not use it.
        """
        directory = self._task_dir(stage)
        if not directory.is_dir():
            return {}
        return {
            p.stem: read_json(p)
            for p in sorted(directory.glob("*.json"))
            if p.stem.isascii() and p.stem.isdigit()
        }

    def summarize(self, stage, expected, **info):
        """Summarize task statuses and merge available provenance for completed tasks.

        Call this after the array (for example under ``--dependency=afterany:<array job>``).
        Serialize calls with other writers to ``manifest.json`` and ``provenance.json``.
        ``expected`` is the number of tasks (ids ``0..expected-1``) or an iterable of the
        expected task ids (for ``--array=1-10`` or sparse ids). A task with no file counts
        as missing, never as done, since a task cancelled while pending writes nothing.

        Marks ``stage`` ``done`` with ``tasks={total, done, failed, running, missing}`` if
        every expected task is done; otherwise marks it ``failed`` with the offending ids
        in ``not_done`` and raises RuntimeError, so the calling job exits non-zero.
        """
        ids = [str(i) for i in (range(expected) if isinstance(expected, int) else expected)]
        counts = {"total": len(ids), "done": 0, "failed": 0, "running": 0, "missing": 0}
        not_done = []
        task_provenance = {}
        for task_id in ids:
            # Read each expected file directly: a directory listing can lag on a shared mount.
            status_path = self.task_path(stage, task_id)
            try:
                entry = read_json(status_path)
            except FileNotFoundError:
                entry = None
            if entry is None:
                counts["missing"] += 1
            elif entry["status"] == "done":
                counts["done"] += 1
                task_id = status_path.stem
                record_path = status_path.with_suffix(".provenance.json")
                try:
                    task_provenance[task_id] = read_json(record_path)
                except FileNotFoundError:
                    pass
                continue
            elif entry["status"] == "failed":
                counts["failed"] += 1
            else:  # pending or running: it did not finish
                counts["running"] += 1
            not_done.append(task_id)

        try:
            provenance = read_json(self.provenance_path)
        except FileNotFoundError:
            provenance = {}
        stage_provenance = provenance.setdefault(stage, {})
        if len(task_provenance) > 0 or "tasks" in stage_provenance:
            stage_provenance["tasks"] = task_provenance
            atomic_write_json(self.provenance_path, provenance)

        if not_done:
            self.mark(stage, "failed", tasks=counts, not_done=not_done, **info)
            raise RuntimeError(
                f"stage {stage!r}: {len(not_done)} of {len(ids)} tasks not done "
                f"({counts}); ids: {not_done}"
            )
        self.mark(stage, "done", tasks=counts, **info)
        return counts

    @contextmanager
    def stage(self, name, task=None):
        """Run a stage body, keeping its manifest status truthful.

        Marks ``running`` on entry and ``done`` on clean exit. On any exception, or on
        SIGTERM (which Python otherwise handles by dying without running any cleanup), marks
        ``failed`` with an ``error`` string and re-raises, so the process exits non-zero and
        ``afterok`` blocks the next stage. The previous SIGTERM handler is restored on exit.
        SIGKILL cannot be caught; a stage killed that way stays ``running``.

        The SIGTERM handler is installed only in the main thread (Python restricts signal
        handlers to it); elsewhere exceptions are still handled.

        With ``task=<id>`` (a job-array task, typically ``$SLURM_ARRAY_TASK_ID``) the status
        goes to that task's own file via :meth:`mark_task` and the manifest is not touched, so
        parallel tasks never race. Fold the results with :meth:`summarize` afterwards.
        """
        if task is None:
            def mark(status, **info):
                self.mark(name, status, **info)
        else:
            def mark(status, **info):
                self.mark_task(name, task, status, **info)

        previous = None
        try:
            previous = signal.signal(signal.SIGTERM, _raise_terminated)
        except ValueError:  # not the main thread
            pass
        try:
            mark("running")
            try:
                yield
            except StageTerminated as exc:
                mark("failed", error=f"terminated by signal {exc.signum} (SIGTERM)")
                raise
            except SystemExit as exc:
                if exc.code in (None, 0):
                    mark("done")
                else:
                    mark("failed", error=f"SystemExit: {exc.code}")
                raise
            except BaseException as exc:
                mark("failed", error=f"{type(exc).__name__}: {exc}")
                raise
            else:
                mark("done")
        finally:
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)


def main(argv=None):
    """Command-line entry point; see the module docstring."""
    p = argparse.ArgumentParser(
        prog="python -m hybrid_patterns.rundir", description="Run directory helper."
    )
    sub = p.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="create a run directory and print its path")
    new.add_argument("root", help="parent directory, on a filesystem every node can see")
    new.add_argument("stages", nargs="+", help="stage names, in order; all start pending")
    new.add_argument("--run-id", help="directory name (default: UTC timestamp)")
    args = p.parse_args(argv)
    run = RunDir.create(args.root, args.stages, run_id=args.run_id)
    print(run.path.resolve())


if __name__ == "__main__":
    main()
