# Design: Pattern 2, Batch fan-out

The QAOA workflow runs end to end on Aer, both locally and on the Slurm testbed. The GHZ
example demonstrates the array mechanics and per-task status tracking. Library helper usage is
in [helpers.md](helpers.md).

## Goal
Show the "run many independent quantum or simulator tasks, then combine the results" shape
as one Slurm job array followed by a collect job. It must run end to end locally on a
simulator with no Slurm, and on the testbed with real Slurm dependencies. Execution class:
hardware-eligible (independent tasks need no Runtime session); see
[execution-classes.md](execution-classes.md).

## Workflow

```
 sbatch --array=0-N-1%K work.sbatch ─afterany─▶ sbatch collect.sbatch
   (N independent tasks, K at a time)             (checks all N, merges results)
   each writes out/<task>.json                    writes result.json
```

The array stage is named `chunk` in the QAOA workflow and `fanout` in the GHZ example.

1. **work** array: task `i` (`SLURM_ARRAY_TASK_ID`) reads its inputs, runs the quantum or
   simulator step, writes `out/<i>.json`, optionally records its own provenance in
   `tasks/<stage>/<i>.provenance.json` (used by the QAOA workflow), and records its own
   status in `tasks/<stage>/<i>.json`.
2. **collect** job: starts once every array task has ended, whatever its exit code
   (`--dependency=afterany:<array job>`). It first calls `RunDir.summarize`, which merges
   available per-task provenance for completed tasks into `provenance.json` and verifies
   that all N task files say `done`. If any is not, it marks the array stage `failed` in the
   manifest and the job exits non-zero without writing `result.json`. Otherwise it merges
   `out/*.json` into `result.json`.

`afterany`, not `afterok`, is deliberate: with `afterok` a failed task makes Slurm cancel
collect, `summarize` never runs, and the manifest keeps saying `pending`. With `afterany`
the failure is recorded in the run directory itself. `afterany` cannot become unsatisfiable,
so `--kill-on-invalid-dep` is not used. Collect also runs after a manual `scancel` of the
array, and then reports the cancelled tasks as not done.

Tasks are independent: no task reads another task's output, and the only coupling is the run
directory on a shared filesystem. `%K` caps how many tasks run at once.

### Two levels: Slurm chunks, QPU jobs with many circuits
A Slurm array does **not** make quantum execution parallel. Separately submitted jobs each go
through the provider's queue, and a QPU runs the jobs it is given in turn (IBM batch mode
runs a few jobs of one batch in parallel, on most backends about five). The realistic way to
run a sweep on hardware is therefore **one job that carries many circuits or parameter sets**:
the Sampler and Estimator primitives take a list of circuits (PUBs), and one PUB can hold a
whole parameter array. The pattern has two levels:

1. **Inner (quantum):** a task builds one multi-PUB job (or one PUB with a parameter array)
   for its slice of the sweep and submits it.
2. **Outer (Slurm):** the array splits the sweep into chunks. Task `i` runs chunk `i`, and
   collect merges the chunks.

The array is worth having when the sweep is too big for one job (job inputs are limited in
size), when the classical work per point (transpile, simulate, post-process) dominates, and
for failure isolation: a failed chunk is re-run alone. On a simulator, `NUM_TASKS` can be
large and the speedup is real. On hardware, keep `NUM_TASKS` small (about 1 to 4, each with a
sizeable chunk): the time is set by the queue and the QPU budget, not by Slurm.

**Mapping tasks to inputs.** The QAOA `submit.sh` takes `CHUNK_SIZE` as its second argument and
writes `grid.json` with the ordered sweep points, `chunk_size`, and `shape` as
`[gamma_count, beta_count]`. It exports `NUM_TASKS = ceil(len(points) / chunk_size)`.
Task `i` reads the slice from `i * chunk_size` up to `(i + 1) * chunk_size`. The GHZ example's
`submit.sh` takes `NUM_TASKS` directly as its second argument.

**Multi-PUB jobs through QRMI (checked in the qrmi 0.27.0 source, not run on hardware).**
`ExecutorSampler.run(pubs)` and `ExecutorEstimator.run(pubs)` (`qrmi.primitives.ibm`) take an
iterable of PUBs, build one program from all of them and submit it as one `executor` job
(a single `task_start`), so a sweep can be one job. Constraints from qrmi's migration notes
(`docs/migration/v0.27.0_ibm_executor.md`):
- Sampler: all PUBs in one `run()` must use the same number of shots; use one `run()` per shot
  count otherwise. The default is 4096 shots, so set `default_shots` explicitly.
- Pre- and post-processing (twirling, mitigation, expectation values) run on the client, on
  the task's CPU and memory.
- The job timeout comes from the QRMI resource configuration
  (`..._QRMI_IBM_QCS_TIMEOUT_SECONDS`), not from `max_execution_time`.
- Resource types: `ibm-quantum-compute-service` and `ibm-quantum-system` only.
**Open:** how many PUBs or how large a parameter array one job accepts, and what it costs in
QPU time, are not documented there; measure on a small run first.

**Open: waiting inside Slurm.** A task that blocks on a QPU queue holds its allocation, and the
testbed's `quantum` partition has a 30-minute limit. A submit-then-poll design (tasks submit
and record the job id, a later stage fetches the results) may fit better than waiting inside
the task.

## Run directory contract
```
<root>/<run_id>/
  manifest.json                      schema version, run_id, status of the array and collect stages
  provenance.json                    stage provenance; tasks merged from completed array tasks
  grid.json                          sweep points, chunk size, and shape (QAOA only)
  tasks/<stage>/<i>.json             per-task status, written only by task i
  tasks/<stage>/<i>.provenance.json  optional per-task provenance, written only by task i
  out/<i>.json                       per-task result, written only by task i
  result.json                        collect output
  logs/                              Slurm output, one file per array task (%A_%a)
```
All writes are atomic (temp file then rename). The run directory is passed to the jobs as an
exported `RUN_DIR` environment variable, and the collect job reads `NUM_TASKS`.

## Library surface (`hybrid_patterns`), only what this pattern needs
- `RunDir.create(root, [stage, "collect"])` creates a run directory with `logs/`. The QAOA
  workflow uses `stage="chunk"` and the GHZ example uses `stage="fanout"`.
- `RunDir.stage(name, task=i)`: context manager that writes the task's status to its own
  file (`running`, then `done`, or `failed` with an `error`, including on SIGTERM), and never
  touches the manifest. `mark_task` is the lower-level call.
- `RunDir.tasks(stage)` and `RunDir.summarize(stage, expected)`: read only `<id>.json` status
  files for live progress (ignoring sidecars such as `<id>.provenance.json`), fold task
  statuses into `manifest.json`, and merge available per-task provenance for completed tasks
  into `provenance.json` (see "Status tracking" and "Per-task provenance").
- `RunDir.stage(name)` without `task`: status of the collect stage, which runs alone.
- `checkpoint.atomic_write_json` / `read_json` for task outputs.
- No Slurm helper: hand-written `.sbatch` files and a short `submit.sh`.
- `provenance.record_task_provenance(path, stage, task_id, **extra)`: writes one task's
  provenance record to `tasks/<stage>/<id>.provenance.json`; `RunDir.summarize` merges
  completed tasks into `provenance[stage]["tasks"]` (see "Per-task provenance").
- **Open: retries.** `retry.with_backoff` should wrap QPU job submission in a task once the
  QAOA workflow uses a real backend.

## Backend selection
The GHZ example uses a local statevector sampler. The QAOA workflow runs locally with
`AerSimulator.from_backend(FakeManilaV2(), seed_simulator=42)`, which uses the Manila noise
model. Each task uses the same simulator seed, so simulated noise can be correlated across
chunks.

**Open: hardware backend selection.** Follow the convention in
[Pattern 1](pattern-01-design.md) by selecting the backend with `HYBRID_BACKEND`, defaulting
to a local simulator, and reading credentials from the environment.

**Open: concurrency and budget on hardware.** Many array tasks submitting to one QPU resource
at once interacts with the quantum partition's limits (`quantum`, node `q1`, 30-minute cap on
the testbed) and queues behind one another at the provider. The IBM Open Plan allows about 10
minutes of QPU time per 28 days per account, and a multi-circuit job uses the same QPU time as
the circuits it contains. Choose `%K` and chunk sizes for hardware runs deliberately, keep
hardware runs small, and measure before claiming anything about speed.

## Workloads

The [GHZ example](../examples/array_fan_out/README.md) demonstrates the array mechanics. Each
task samples the same circuit (four qubits by default) with its task ID as the seed. Collect
merges the counts and records the fraction of all-zero or all-one outcomes as `ghz_weight`.

The [QAOA workflow](../patterns/02-batch-fan-out/README.md) sweeps a 4×4 grid of gamma and beta
values for single-layer QAOA on a two-qubit Max-Cut problem. Each task evaluates one chunk
in a single Estimator call with a parameter array. Collect reconstructs the landscape with
gamma rows and beta columns and writes `grid` and `best_point` to `result.json`. The objective
is the negative expected cut, so its minimum gives the largest estimated cut. The local
runner calls the same workers in task order and then runs the collector.

## Status tracking for concurrent tasks

### Problem
`RunDir.mark` reads all of `manifest.json`, edits one stage, and rewrites the file
(`atomic_write_json`). The atomic rename protects readers from partial files, but not writers
from each other: two array tasks that call `mark` at the same time both read the old
manifest, and the later rename silently discards the earlier task's update (lost update).
`mark` therefore needs a single writer at a time, while an array has many tasks reporting on
the same stage.

Requirements: N concurrent tasks each report `running`/`done`/`failed`; the collect stage can
tell whether every task finished; no updates are lost; it works on the testbed's shared
mount.

### Filesystem semantics that matter
The testbed shares `/shared` as a bind mount of a host directory, visible on every node.
Treat it as NFS-like even if the underlying behavior is better:

- `rename(2)` within one directory is atomic, and `atomic_write_json` already relies on it.
- Readers may briefly see stale directory entries or file attributes. Do not assume a
  just-created file is visible to another node instantly.
- `fcntl`/`flock` advisory locks are unreliable on NFS: `flock` may be emulated or local to
  one client, and `fcntl` locks need a working lock daemon. Neither is guaranteed to work
  across nodes on a bind mount of a host directory, and a failed lock would silently bring
  the lost-update bug back.
- Appends from multiple clients are not safe.

So the design avoids locks entirely and uses only atomic rename.

### Design
One status file per array task, plus an on-demand aggregator.

- Each task writes only `tasks/<stage>/<task>.json`, holding status, timestamps and `error`.
  No file has two writers, so there is nothing to race on. A task killed mid-write leaves its
  previous file intact, and a requeued task overwrites only its own file.
- Array tasks never write `manifest.json`. It is not kept live during the array.
- The collect stage calls `RunDir.summarize(stage, expected)`, the only manifest writer for
  that stage. It marks the stage `done` only if every expected task is done; otherwise it
  marks it `failed`, records the ids that are not done, and raises so the job exits
  non-zero.
- The manifest records counts (`total/done/failed/running/missing`) and, on failure, the ids
  in `not_done`. Full error text stays in the per-task files.

```python
with run.stage("fanout", task=int(os.environ["SLURM_ARRAY_TASK_ID"])):
    ...                                # writes tasks/fanout/<id>.json, never manifest.json

run.tasks("fanout")                    # {task_id: entry} from the per-task files
run.summarize("fanout", expected=64)   # in the collect stage
```

`expected` is a count (ids `0..N-1`) or an iterable of ids, for `--array=1-10` or sparse ids.

### Limits
- One small file per task: intended for hundreds to low thousands of tasks per stage.
- The manifest entry for the fan-out stage is updated only when `summarize` runs. Use
  `run.tasks(stage)` for live progress.
- A task cancelled while pending writes no file, so it counts as `missing`, never as done.
- A directory listing on a shared mount can lag, so `summarize` does not use one: it reads
  each expected id's file directly and counts a missing file as `missing`. (`run.tasks` does
  list the directory, so use it for live progress only. A direct lookup can still be briefly
  stale on NFS-like mounts.)
- No attempt counter: a requeued task overwrites its own file.

## Per-task provenance
`provenance.record_stage` rewrites the whole run-level `provenance.json`, so parallel tasks
would race on it and overwrite one another under the shared stage key (`chunk`). Per-task
provenance uses the same one-file-per-task, single-collector pattern as task status:

- **Per-task writes:** workers call `provenance.record_task_provenance(run.provenance_path, stage, task_id, **extra)`,
  which atomically writes `provenance.collect(**extra)` to `tasks/<stage>/<id>.provenance.json`
  (via `run.task_path(stage, task_id).with_suffix(".provenance.json")`, so `"007"` and `7`
  both normalize to `7`). The QAOA worker writes `status: "done"` after `out/<id>.json` and
  before `run.stage` marks the task `done`.
- **Merge:** `RunDir.summarize(stage, expected)` reads available `.provenance.json` files for
  expected `done` tasks, replaces only `provenance[stage]["tasks"]` (preserving sibling fields
  and other stages), and writes `provenance.json` atomically. All writers to `provenance.json`
  (`summarize` and `record_stage`) must still run one at a time. `RunDir.tasks(stage)` filters
  to ASCII-digit stems (`3.json`, not `3.provenance.json`).
- **Failures, retries, and optional provenance:** on failure, the QAOA worker writes
  `status: "failed"` with `error_message` set to `type(exc).__name__` only (full error stays
  in `tasks/<stage>/<id>.json`) before marking the task `failed`; on retry, it deletes any
  prior `<id>.provenance.json` at attempt start. Workers that skip provenance still count as
  `done`. If no records are merged, `summarize` clears an existing `"tasks"` map to `{}` (or
  skips writing `provenance.json` if the stage never had one). On partial failure, completed
  tasks are published while failed records stay in their per-task files.

## Failure handling
| Failure | Behaviour |
|---|---|
| a task raises or is killed by SIGTERM (timeout, `scancel`) | its status file says `failed` with an `error` and any task provenance says `failed` with `type(exc).__name__`; collect still runs (`afterany`), publishes completed-task provenance, `summarize` marks the array stage `failed` with the id in `not_done`, and collect exits non-zero |
| a task is killed by SIGKILL (for example out of memory) | its file stays `running`; collect runs and counts it as not done (`running` in the counts) |
| a task is cancelled while pending | no file is written; collect counts it as `missing` |
| every task is done | `summarize` merges available per-task provenance and marks the array stage `done` with counts, and collect merges the outputs |
| one task needs a re-run | resubmit `work.sbatch` for that id (`--array=<id>`) with `RUN_DIR` exported; it clears its prior provenance file and overwrites its own files; then submit collect again to rebuild `provenance.json` |
| duplicate submit | `RunDir.create` refuses an existing run id; tasks themselves do not refuse to overwrite their outputs |

**Open:** there is no helper script yet for the single-task re-run in the table. Collect must
be submitted again by hand with `NUM_TASKS` exported.

## Testing
- Unit (CI, simulator only): parallel tasks lose no updates and leave the manifest unchanged;
  a failing or SIGTERMed task is recorded in its own file; `summarize` for success and for
  failed, running and missing tasks; parallel per-task provenance (shared start signal,
  sparse ID `"007"`, no lost updates), no-provenance skip, partial failure + `RunDir.tasks()`
  filtering, and retry-failure cleanup (`tests/test_library.py`); the example run locally task
  by task plus collect; collect failing when a task is missing; `submit.sh` against a fake
  `sbatch` (`tests/test_example_array_fan_out.py`).
- `tests/test_patterns/02-batch-fan-out/test_array_fan_out.py` runs the QAOA sweep locally
  (including merged per-task provenance), checks collection failures for missing/failed tasks,
  retry-then-failure provenance cleanup, and invalid grid sizes, and tests Slurm submission
  and cleanup with a fake `sbatch`.
- Integration (`@pytest.mark.integration`, testbed only). All four fan-out tests in
  `tests/test_slurm_chain_integration.py` passed on the Slurm v0.3.1 testbed on 2026-12-05.
  The QAOA tests used Aer. See [Testing on the testbed](testing-on-the-testbed.md).
  - The GHZ tests `test_job_example_array_fan_out` and
    `test_job_example_array_failed_tasks_are_recorded` cover successful collection and verify that
    the collector runs after worker failures, records them in the manifest, and exits non-zero.
  - `test_job_array_fan_out` checks that all expected chunks finish, the collector reconstructs
    the 4×4 grid, and the best point is near `(π/2, π/8)`.
  - `test_collect_fails_when_chunk_statuses_are_missing` passes `--shots 0` so workers exit before
    writing task statuses. It checks that the collector runs, exits non-zero, records the missing
    chunk IDs in `not_done`, and leaves no `result.json`.

## Out of scope
Locking the manifest, an attempt counter for requeued tasks, dynamic task generation, task
dependencies inside the array, Pattern 4 and the mitigation wrapper, and anything needing a
Runtime session.
