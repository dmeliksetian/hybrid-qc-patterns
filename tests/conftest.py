import os
import stat

import pytest


@pytest.fixture
def fake_slurm(tmp_path):
    """Fake ``sbatch``/``scancel`` on PATH that log every call to ``calls.log``.

    ``make(first_id, fail_on=None)`` returns an env dict for subprocesses. ``sbatch`` prints
    consecutive job ids from ``first_id``; on call number ``fail_on`` it prints an error and
    exits 1. Read the log from ``make.log``.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"

    def make(first_id, fail_on=None):
        fail = ""
        if fail_on:
            fail = f'[ "$n" = "{fail_on}" ] && {{ echo "sbatch: error: fake" >&2; exit 1; }}\n'
        script = (
            f'#!/bin/bash\nn=$(( $(grep -c ^sbatch {log} 2>/dev/null || true) + 1 ))\n'
            f'echo "sbatch $*" >> {log}\n{fail}echo $(({first_id} + n - 1))\n'
        )
        (bin_dir / "sbatch").write_text(script)
        (bin_dir / "scancel").write_text(f'#!/bin/bash\necho "scancel $*" >> {log}\n')
        for name in ("sbatch", "scancel"):
            (bin_dir / name).chmod((bin_dir / name).stat().st_mode | stat.S_IXUSR)
        return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    make.log = log
    return make
