"""Atomic JSON persistence, the only coupling between chained Slurm jobs."""

import json
import os
import tempfile
from pathlib import Path


def atomic_write_json(path, obj):
    """Write ``obj`` as JSON so a reader never sees a partial file.

    The data goes to a temp file in the same directory and is renamed over ``path``
    (atomic on POSIX filesystems, including a shared bind mount).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_json(path):
    """Load JSON from ``path`` (raises FileNotFoundError if a previous stage did not write it)."""
    with open(path) as f:
        return json.load(f)
