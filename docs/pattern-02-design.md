# Pattern 2 design: status tracking for job arrays

Status: implemented in `src/hybrid_patterns/rundir.py`. Usage is in
[helpers.md](helpers.md); a runnable example is `examples/array_fan_out/`.

## Problem

`RunDir.mark` reads all of `manifest.json`, edits one stage, and rewrites the file
(`atomic_write_json`). The atomic rename protects readers from partial files, but not
writers from each other: two array tasks that call `mark` at the same time both read the
old manifest, and the later rename silently discards the earlier task's update (lost
update). `RunDir.mark` therefore needs a single writer at a time, while Pattern 2 (batch
fan-out as a Slurm job array) has many tasks reporting on the same stage.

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
  to one client, and `fcntl` locks need a working lock daemon. Neither is guaranteed to
  work across nodes on a bind mount of a host directory, and a failed lock would silently
  bring the lost-update bug back.
- Appends from multiple clients are not safe.

So the design avoids locks entirely and uses only atomic rename.

## Design

**One status file per array task, plus an on-demand aggregator.**

- Each task writes only `tasks/<stage>/<task>.json` (via `atomic_write_json`), holding
  status, timestamps and `error`. No file has two writers, so there is nothing to race on.
  A task killed mid-write leaves its previous file intact, and a requeued task overwrites
  only its own file.
- Array tasks never write `manifest.json`. It is not kept live during the array.
- The stage that runs `afterok` on the array calls `RunDir.summarize(stage, expected)`.
  It is the only manifest writer for that stage: it lists the task files, records the
  counts, and marks the stage `done` only if every expected task is done.
- The manifest records counts (`total/done/failed/running/missing`) and, on failure, the ids
  of tasks that are not done (`not_done`). Full error text stays in the per-task files.

Layout under the run directory:

```
tasks/<stage>/<task>.json   {"status": ..., "<status>_utc": ..., "error": ...}
```

## API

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

## Limits

- One small file per task: intended for hundreds to low thousands of tasks per stage.
- The manifest entry for the stage is updated only when `summarize` runs, not while tasks
  are running. Use `run.tasks(stage)` to look at live progress.
- A task cancelled while pending writes no file, so it counts as `missing`, never as done.
- A directory listing on a shared mount can lag, so `summarize` checks for each expected id
  instead of trusting the number of files found.
- No attempt counter: a requeued task overwrites its own file.
- Throttled arrays (`--array=0-99%10`, as in the example) work unchanged.

## Not verified

The design is correct on any filesystem with atomic `rename`, but it has only been tested
locally. `tests/test_slurm_chain_integration.py::test_job_array_fan_out` exercises it on the
testbed and still needs to be run there.
