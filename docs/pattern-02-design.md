# Pattern 2 design proposal: status tracking for job arrays

Status: **Option A accepted and implemented** (`RunDir.stage(name, task=)`, `mark_task`,
`tasks`, `summarize`; example in `examples/array_fan_out/`). The rest of this document is
the original proposal, kept for the reasoning.

Decisions on the open questions: aggregate on demand in the collect stage (the manifest is
not live during the array); the manifest records counts plus the ids of tasks that are not
done, with full errors left in the per-task files; no attempt counter for now.

## Problem

`RunDir.mark` reads all of `manifest.json`, edits one stage, and rewrites the file
(`atomic_write_json`). The atomic rename protects readers from partial files, but not
writers from each other: two array tasks that call `mark` at the same time both read the
old manifest, and the later rename silently discards the earlier task's update (lost
update). `docs/helpers.md` therefore forbids marking the same stage from parallel tasks,
and Pattern 2 (batch fan-out as a Slurm job array) needs exactly that.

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

Sketch of the API (names are suggestions, for discussion):

```python
with run.stage("fanout", task=int(os.environ["SLURM_ARRAY_TASK_ID"])):
    ...                       # writes tasks/fanout/<id>.json, never manifest.json

run.summarize("fanout", expected=64)   # in the collect stage: lists tasks/fanout/,
                                       # marks the stage done only if all 64 are done
```

The collect stage runs under `--dependency=afterok:<array job id>`, so it only starts when
every task exited 0; the aggregator then double-checks the files and fails loudly on a
missing or `failed` entry rather than trusting the dependency alone.

Layout under the run directory:

```
tasks/<stage>/<array_task_id>.json   {"status": ..., "<status>_utc": ..., "error": ...}
```

## Open questions for you

1. Is "aggregate on demand in the collect stage" acceptable, or do you want the manifest
   kept live while the array runs (this would bring back a writer race, so I would avoid it)?
2. Array sizes expected for the mentee examples (affects whether many small files matter)?
3. Should `summarize` write the per-task failures into the manifest, or only counts?
4. Throttled arrays (`--array=0-99%10`) and `--requeue`: a requeued task overwrites its own
   file, which is fine, but should we record an attempt counter?
