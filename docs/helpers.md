# Helper library: `hybrid_patterns`

Small, dependency-light plumbing for chained hybrid jobs. Import from the submodule, e.g.
`from hybrid_patterns.rundir import RunDir`. Everything is plain Python plus Qiskit's
version lookup; nothing here touches a QPU or needs Slurm to import.

There is deliberately no helper that writes or submits sbatch scripts. Job scripts are
plain `.sbatch` files you read and edit, and chaining is a few lines of `sbatch` in a
`submit.sh`; see `examples/two_stage_chain/`.

| Module | Use it to |
|---|---|
| `rundir` | create the shared run directory and track per-stage status |
| `checkpoint` | read/write JSON without ever exposing a half-written file |
| `provenance` | record versions, Slurm ids and backend info next to results |
| `retry` | retry flaky calls with exponential backoff |

## The idea

Chained Slurm jobs share nothing in memory. They agree on one **run directory** on a
shared filesystem; each stage reads what the previous stage wrote and writes its own
output. That makes every stage re-runnable on its own.

```
<root>/<run_id>/
    manifest.json                       schema version, run_id, per-stage status
    provenance.json                     one entry per stage (array tasks merged under [stage]["tasks"])
    tasks/<stage>/<id>.json             per-task status for job arrays
    tasks/<stage>/<id>.provenance.json  optional per-task provenance for job arrays
    logs/                               Slurm stdout/stderr
    ...                                 your stage outputs (JSON via checkpoint)
```

## Example (generic, two stages)

The Slurm side is plain files. `a.sbatch` and `b.sbatch` are ordinary job scripts that
read `$RUN_DIR`; `submit.sh` chains them:

```bash
RUN_DIR=$(python -m hybrid_patterns.rundir new /shared/data/my-runs stage_a stage_b)

export RUN_DIR          # sbatch passes the environment to the jobs

A=$(sbatch --parsable --output="$RUN_DIR/logs/%j-a.out" a.sbatch)
B=$(sbatch --parsable \
    --output="$RUN_DIR/logs/%j-b.out" \
    --dependency=afterok:$A --kill-on-invalid-dep=yes b.sbatch) || { scancel $A; exit 1; }
```

A complete version is `examples/two_stage_chain/submit.sh`. Start each `.sbatch` with
`set -euo pipefail` so a failing setup line fails the job; that is what makes `afterok`
meaningful.

Pass `RUN_DIR` by exporting it, not with `sbatch --export=ALL,RUN_DIR=...`: on the testbed
the latter makes slurmd fetch the user environment and crash with `clone: Operation not
permitted`.

```python
# Inside a.py
from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.provenance import record_stage
from hybrid_patterns.rundir import RunDir

run = RunDir(args.run_dir)
with run.stage("stage_a"):      # running -> done; failed on exception or SIGTERM
    atomic_write_json(run.path / "a_output.json", {"x": 1})
    record_stage(run.provenance_path, "stage_a", seed=7)
```

## Module notes

**`rundir.RunDir`** — `create` refuses to reuse an existing id and makes `logs/` (Slurm does not create the `--output` directory; a missing one loses the log).
`stage(name)` is a context manager for the body of a stage: it marks `running` on entry and
`done` on clean exit, and on any exception **or SIGTERM** (Slurm's signal for timeout and
`scancel`, which Python otherwise handles by exiting without running cleanup) it marks
`failed` with an `error` string, re-raises, and exits non-zero so `afterok` blocks the next
stage. The previous SIGTERM handler is restored afterwards. SIGKILL cannot be caught.
`mark(stage, status, **info)` is the lower-level call and takes `pending|running|done|failed`.
It rewrites the whole manifest without locking, so it needs a single writer at a time.

**Job arrays.** Parallel array tasks must not call `mark` or `record_stage`. Use
`with run.stage("fanout", task=os.environ["SLURM_ARRAY_TASK_ID"]):` (or `mark_task`), which
writes only `tasks/<stage>/<task>.json`: one writer per file, atomic rename, no lock, so it
is safe on the shared mount. Then, in the stage that runs `afterany` on the array (so it runs
even if a task failed), call `run.summarize("fanout", expected=N)` (`N` tasks `0..N-1`, or an
iterable of ids). It is the only manifest writer (and must be serialized with any other writer
to `manifest.json` or `provenance.json`); it records `tasks={total, done, failed, running, missing}`,
merges available per-task provenance for `done` tasks into `provenance[stage]["tasks"]`
(preserving other stages and sibling fields, publishing completed tasks even on partial failure,
clearing an existing `"tasks"` map to `{}` if none remain, or skipping `provenance.json` if the
stage never had one), and marks the stage `done`, or marks it `failed` with the offending ids in
`not_done` and raises so the job exits non-zero. A task with no file counts as missing.
`run.tasks(stage)` returns only the `<id>.json` status entries (ignoring sidecars such as
`<id>.provenance.json`). A requeued task overwrites its own file. Expect hundreds to low
thousands of small files per stage. See `examples/array_fan_out/` and
[pattern-02-design.md](pattern-02-design.md).

**`checkpoint`** — `atomic_write_json` writes a temp file in the same directory and
renames it over the target, so a reader (or a job killed mid-write) never sees partial
data. On failure the old file is kept and the temp file removed.

**`provenance`** — records only an allowlist of environment variables (`ENV_KEYS`),
because the real environment holds API keys on the testbed. `record_stage` updates one
key of `provenance.json` and leaves the others alone; it rewrites the whole file without
locking, so keep a single writer at a time and never call it from parallel tasks. For
job arrays, call `record_task_provenance(run.provenance_path, stage, task_id, **extra)`:
it normalizes `task_id` (`"007"` and `7` both map to `7`) and atomically writes
`tasks/<stage>/<id>.provenance.json`, which `RunDir.summarize` merges into
`provenance[stage]["tasks"]`. By convention (see `patterns/02-batch-fan-out/work.py`),
unlink any prior `<id>.provenance.json` at the start of a retry, write `status="done"`
after writing task output and before `run.stage` marks the task `done`, and on failure
write `status="failed"` with `error_message=type(exc).__name__` before marking `failed`
(failed records stay in their per-task files and are omitted from `provenance.json`).
- Git metadata in every record: `git_commit` (from `HYBRID_GIT_COMMIT` if set, else
  `git rev-parse HEAD` in `repo_dir` or the repo containing `hybrid_patterns`),
  `git_dirty` (`true`/`false` from `HYBRID_GIT_DIRTY` or `git status --porcelain`), and
  `git_error` (non-null reason string when lookup fails, instead of silently dropping).
- Hardware QPU provenance: `provenance.qpu_account_info(resource)` reads
  `<resource_id>_QRMI_IBM_QCS_SERVICE_CRN` explicitly (intentionally omitted from
  `ENV_KEYS`) and safely reads `session_id` from `resource.metadata()`. Pass
  `service_crn` and `session_id` to `record_stage` on hardware runs.

**Privacy note:** A service CRN is not a credential, but it contains the IBM Cloud
account ID and instance ID. Storing it inside untracked run directories is fine, but
strip `service_crn` before pasting `provenance.json` into a GitHub issue, PR, or blog
post.

**`retry.with_backoff`** — retries only the exceptions in `retry_on` (default
`ConnectionError`, `TimeoutError`), waits `base_delay * 2**n` capped at `max_delay`, and
re-raises the last error. Wrap QPU job *submission* only. Never wrap result retrieval or
anything that may already have reached the QPU, or you can pay for the same work twice.

## Testbed notes (slurm-qiskit-cluster v0.3.1)

- Shared path: `/shared` (bind mount of the host `shared/` dir, on every node including
  login). Put run directories under `/shared/data/...`. `/data` is a different volume.
- Partitions: `normal` (c1, c2) and `quantum` (q1, 30-minute cap).
- QPU jobs use `--partition=quantum --gres=qpu:1 --qpu=<name>`; IBM resources use the
  `ibm-quantum-compute-service` type and `QRMI_IBM_QCS_*` variables. Never use the old
  `qiskit-runtime-service` / `QRMI_IBM_QRS_*` names (they stop working on 2026-11-21).
- Python packages come from `/shared/pyenv`; `hybrid_patterns` is not installed there,
  so add the repo's `src/` to `PYTHONPATH` in the `.sbatch` file.

## Testing your own code

`tests/test_library.py` shows each helper under test, and the example's tests run `submit.sh` against a fake `sbatch`. Unit tests must not need Slurm or a QPU; mark anything that does
`@pytest.mark.integration`.
