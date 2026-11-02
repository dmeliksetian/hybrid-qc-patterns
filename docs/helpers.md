# Helper library: `hybrid_patterns`

Small, dependency-light plumbing for chained hybrid jobs. Import from the submodule, e.g.
`from hybrid_patterns.rundir import RunDir`. Everything is plain Python plus Qiskit's
version lookup; nothing here touches a QPU or needs Slurm to import.

| Module | Use it to |
|---|---|
| `rundir` | create the shared run directory and track per-stage status |
| `checkpoint` | read/write JSON without ever exposing a half-written file |
| `provenance` | record versions, Slurm ids and backend info next to results |
| `slurm` | render sbatch scripts and submit them as a dependency chain |
| `retry` | retry flaky calls with exponential backoff |

## The idea

Chained Slurm jobs share nothing in memory. They agree on one **run directory** on a
shared filesystem; each stage reads what the previous stage wrote and writes its own
output. That makes every stage re-runnable on its own.

```
<root>/<run_id>/
    manifest.json     schema version, run_id, per-stage status
    provenance.json   one entry per stage
    scripts/          rendered sbatch scripts
    logs/             Slurm stdout/stderr
    ...               your stage outputs (JSON via checkpoint)
```

## Example (generic, two stages)

```python
from pathlib import Path
from hybrid_patterns.rundir import RunDir
from hybrid_patterns.slurm import SbatchJob, render_script, submit_chain

# At submit time
run = RunDir.create("/shared/data/my-runs", stages=["stage_a", "stage_b"])
jobs = [
    SbatchJob(name="a", command=f"python -u a.py --run-dir {run.path}",
              output=f"{run.logs_dir}/%j-a.out"),
    SbatchJob(name="b", command=f"python -u b.py --run-dir {run.path}",
              output=f"{run.logs_dir}/%j-b.out"),
]
scripts = []
for job in jobs:
    path = run.scripts_dir / f"{job.name}.sbatch"
    path.write_text(render_script(job))
    scripts.append(path)
print(submit_chain(scripts))  # b starts only if a succeeded
```

```python
# Inside a.py
from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

run = RunDir(args.run_dir)
run.mark("stage_a", "running")
try:
    atomic_write_json(run.path / "a_output.json", {"x": 1})
    record_stage(run.provenance_path, "stage_a", seed=7)
except BaseException as exc:
    run.mark("stage_a", "failed", error=f"{type(exc).__name__}: {exc}")
    raise                      # non-zero exit => afterok blocks stage b
run.mark("stage_a", "done")
```

## Module notes

**`rundir.RunDir`** — `create` refuses to reuse an existing id and makes `scripts/` and
`logs/` (Slurm does not create the `--output` directory; a missing one loses the log).
`mark(stage, status, **info)` takes `pending|running|done|failed`. Stages run one after
another under `afterok`, so the manifest is rewritten whole without locking; do not mark
the same stage from parallel tasks.

**`checkpoint`** — `atomic_write_json` writes a temp file in the same directory and
renames it over the target, so a reader (or a job killed mid-write) never sees partial
data. On failure the old file is kept and the temp file removed.

**`provenance`** — records only an allowlist of environment variables (`ENV_KEYS`),
because the real environment holds API keys on the testbed. `record_stage` updates one
key of `provenance.json` and leaves the others alone.

**`slurm`** — `SbatchJob` holds the options; site-specific ones go in `directives`
(e.g. `--gres=qpu:1`). `env` values are shell-quoted, but `setup` and `command` are
inserted as written, so `shlex.quote` any path you interpolate. Scripts run with
`set -euo pipefail`, which is what makes `afterok` meaningful. `submit_chain` adds
`--dependency=afterok:<previous>` and `--kill-on-invalid-dep=yes`, so a failed stage
cancels the rest instead of leaving them pending forever, and it cancels
already-submitted jobs if a later `sbatch` fails. Its `run`/`sbatch`/`scancel` arguments
exist for testing with a fake runner.

**`retry.with_backoff`** — retries only the exceptions in `retry_on` (default
`ConnectionError`, `TimeoutError`), waits `base_delay * 2**n` capped at `max_delay`, and
re-raises the last error. Wrap QPU job *submission* only. Never wrap result retrieval or
anything that may already have reached the QPU, or you can pay for the same work twice.

## Testbed notes (slurm-qiskit-cluster v0.3.0)

- Shared path: `/shared` (bind mount of the host `shared/` dir, on every node including
  login). Put run directories under `/shared/data/...`. `/data` is a different volume.
- Partitions: `normal` (c1, c2) and `quantum` (q1, 30-minute cap).
- QPU jobs use `--partition=quantum --gres=qpu:1 --qpu=<name>`; IBM resources use the
  `ibm-quantum-compute-service` type and `QRMI_IBM_QCS_*` variables. Never use the old
  `qiskit-runtime-service` / `QRMI_IBM_QRS_*` names (they stop working on 2026-11-21).
- Python packages come from `/shared/pyenv`; `hybrid_patterns` is not installed there,
  so add the repo's `src/` to `PYTHONPATH` in the job's `setup` lines.

## Testing your own code

`tests/test_library.py` shows each helper under test, including a fake `sbatch` runner
for `submit_chain`. Unit tests must not need Slurm or a QPU; mark anything that does
`@pytest.mark.integration`.
