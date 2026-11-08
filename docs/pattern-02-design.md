# Pattern 2 design: status tracking for job arrays

Status: **decided and implemented: Option A** (one status file per array task plus an
on-demand aggregator). The options analysis below is kept as the record of why.

## Decision

- Array tasks never write `manifest.json`. Each task writes only
  `tasks/<stage>/<task>.json`, through `RunDir.stage(name, task=...)` or `mark_task`.
- The stage that runs `afterok` on the array calls `RunDir.summarize(stage, expected)`,
  the only manifest writer for that stage. The manifest is **not** live during the array.
- The manifest gets counts (`total/done/failed/running/missing`) and, on failure, the ids of
  tasks that are not done (`not_done`). Full error text stays in the per-task files.
- No attempt counter for now: a requeued task overwrites its own file.
- Expected scale: hundreds to low thousands of small files per stage.

See `docs/helpers.md` for usage and `examples/array_fan_out/` for a runnable example.

## Problem

`RunDir.mark` reads all of `manifest.json`, edits one stage, and rewrites the file
(`atomic_write_json`). The atomic rename protects readers from partial files, but not
writers from each other: two array tasks that call `mark` at the same time both read the
old manifest, and the later rename silently discards the earlier task's update (lost
update). `RunDir.mark` therefore needs a single writer at a time, and Pattern 2 (batch
fan-out as a Slurm job array) needs many tasks reporting on the same stage.

Requirements: N concurrent tasks each report `running`/`done`/`failed`; a final stage
(`afterok` on the whole array) can tell whether every task finished; no updates are lost;
works on the testbed's shared mount.

## Filesystem semantics that matter

The testbed shares `/shared` as a bind mount of a host directory, visible on every node.
Treat it as NFS-like even if the underlying behavior is better:

- `rename(2)` within one directory is atomic, and `atomic_write_json` already relies on it.
- Readers may briefly see stale directory entries or file attributes (attribute and
  lookup caching). Do not assume a just-created file is visible to another node instantly.
- `fcntl`/`flock` advisory locks are unreliable on NFS: `flock` may be emulated or local
  to one client, `fcntl` locks need a working lock daemon, and neither is guaranteed to
  work across nodes on a bind mount of a host directory. Lock *files* created with
  `O_CREAT|O_EXCL` are more portable but leave stale locks when a task is killed.
- Appends from multiple clients are not safe.

## Options

### A. One status file per array task, plus an aggregator

Each task writes only `tasks/<stage>/<array_task_id>.json` (via `atomic_write_json`),
containing status, timestamps and `error`. No file is ever written by two tasks, so there
is nothing to race on. `manifest.json` stays untouched during the array. A cheap aggregator
(`RunDir.tasks(stage)` for reading; and a final step run by the following stage or by
`submit.sh`) lists the directory and writes one summary entry into the manifest, e.g.
`{"status": "done", "tasks": {"total": 64, "done": 64, "failed": 0}}`.

- Pros: no locking, correct on any filesystem with atomic rename; a task killed mid-write
  leaves its previous file intact; per-task detail (errors, timings) is kept; re-running a
  single failed task overwrites only its own file; works with `RunDir.stage` (the same
  context manager can take a task id).
- Cons: many small files (one per task; fine for the hundreds-to-low-thousands range, worth
  noting for larger arrays); the aggregate manifest status is only updated when the
  aggregator runs; a directory listing on NFS may lag, so the aggregator should compare the
  number of files with the expected array size rather than trust an empty or short listing.
  Tasks that never started (cancelled while pending) have no file, so "missing" must count
  as not-done.

### B. File lock around the manifest

Wrap read-modify-write in a lock (`fcntl.flock` or an `O_EXCL` lock file).

- Pros: one manifest remains the single source of truth; no new layout.
- Cons: the reliability problems above. A silent lock failure on the shared mount
  reintroduces the lost-update bug with no error, which is the worst failure mode. A
  stale lock from a SIGKILLed task blocks every other task unless there is a timeout and
  stealing logic. All N tasks serialize on one file and rewrite it N times (O(N^2) bytes
  written). It adds complexity to a helper that is meant to stay small.

### C. Leave array tasks out of the manifest

The manifest tracks only the array as one stage; Slurm (`sacct`, `squeue`) is the source of
truth for per-task state, and tasks write only their outputs (`out/<id>.json`).

- Pros: simplest; nothing new to build.
- Cons: the run directory stops being self-describing, which is the point of the
  manifest. `sacct` needs slurmdbd, may be unavailable or purged after a cluster restart
  (job ids restart while old rows remain), and is not reachable from a laptop that only has
  the copied run directory. A failed task leaves no recorded error. Output-file presence
  is a weak signal (a task can crash after writing).

## Recommendation: Option A

Per-task files are the only option whose correctness does not depend on locking behaviour
of the shared mount: every file has exactly one writer and every write is the existing
atomic temp-file-plus-rename. It keeps the manifest self-describing (through the
aggregate summary), keeps per-task errors, and is the natural fit for `RunDir.stage`.
Option B is rejected because its failure mode is silent on NFS-like storage; option C
loses information the run directory is supposed to carry.

API (as implemented in `src/hybrid_patterns/rundir.py`):

```python
with run.stage("fanout", task=int(os.environ["SLURM_ARRAY_TASK_ID"])):
    ...                       # writes tasks/fanout/<id>.json, never manifest.json

run.tasks("fanout")           # {task_id: entry} from the per-task files
run.summarize("fanout", expected=64)   # in the collect stage: marks the stage done only
                                       # if all 64 are done, else marks it failed and raises
```

`expected` is a count (ids `0..N-1`) or an iterable of ids, for `--array=1-10` or sparse
ids. The collect stage runs under `--dependency=afterok:<array job id>`, so it only starts
when every task exited 0; `summarize` then double-checks the files and fails loudly on a
missing, running or `failed` entry rather than trusting the dependency alone.

Layout under the run directory:

```
tasks/<stage>/<task>.json   {"status": ..., "<status>_utc": ..., "error": ...}
```

## Resolved questions

1. Aggregate on demand in the collect stage; keeping the manifest live would bring back the
   writer race.
2. Array size for the mentee examples was not specified; the design assumes up to low
   thousands of tasks. Revisit if a pattern needs more.
3. `summarize` writes counts and the ids of tasks that are not done, not their errors.
4. Throttled arrays (`--array=0-99%10`, used by the example) are fine. `--requeue` overwrites
   the task's own file; no attempt counter.

## Not verified

The per-task approach is correct on any filesystem with atomic `rename`, but it has only been
tested locally. `tests/test_slurm_chain_integration.py::test_job_array_fan_out` exercises it on
the testbed and still needs to be run there.
