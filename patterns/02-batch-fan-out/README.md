# Pattern: Batch fan-out

The QAOA sweep runs locally on Aer and has passed Slurm integration tests on the testbed.

## GHZ example

The [GHZ example](../../examples/array_fan_out/README.md) shows how a Slurm job array assigns
task IDs, records each task's status, and triggers a collector. Each task samples the same GHZ
circuit with a local statevector sampler, using its array task ID as the random seed. It writes
its measurement counts to `out/<id>.json` and its status to `tasks/fanout/<id>.json`.

The collector runs after every task has ended (`afterany`). If all tasks succeed, it sums their
counts and records the fraction of all-zero or all-one outcomes in `result.json` as `ghz_weight`.
If any task fails or is missing, it records the task IDs in `manifest.json` and exits non-zero.

## QAOA workflow

The pattern implements a 16-point parameter sweep for single-layer QAOA on a two-qubit
Max-Cut problem. The grid pairs four values of gamma with four values of beta. Each task
evaluates one chunk of the grid, and the collector reconstructs the objective landscape and
selects the best parameter pair.

### Problem
Run many independent quantum or simulator tasks (parameter points, circuits, seeds) as one
Slurm job array, then collect the results in a single step that knows whether every task
finished.

### Execution class
`hardware-eligible`: independent tasks need no session. The QAOA workflow runs locally on
Aer with the Manila noise model from `FakeManilaV2`. Every task uses `seed_simulator=42`,
so simulated noise can be correlated across chunks. See
[docs/execution-classes.md](../../docs/execution-classes.md).

### Slurm mechanism
Fan-out does not make quantum execution parallel: separately submitted jobs queue at the
provider. On hardware, put many circuits or parameter sets into **one job** (a multi-PUB job or
a parameter array), and use the Slurm array to split a large sweep into chunks, one job per
task. The array pays off for simulator runs, for heavy classical work per point, and for
isolating failures. See [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

A job array (`sbatch --array=0-N-1%K`, the `%K` capping concurrent tasks) is followed by a
collect job with `--dependency=afterany:<array job>`, which starts once every task has ended,
whatever its exit code.
`submit.sh` creates the run directory and writes the sweep points and chunk size to
`grid.json` before submitting jobs. It computes the task count as
`ceil(len(points) / chunk_size)` and exports `RUN_DIR` and `NUM_TASKS`.

Tasks never write `manifest.json` or `provenance.json`. Each writes its own
`tasks/chunk/<task>.json` through `RunDir.stage("chunk", task=...)` and
`tasks/chunk/<task>.provenance.json` through `provenance.record_task_provenance`, and the
collect stage folds both with `RunDir.summarize`.
Rationale: [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

### Quantum step
Task `i` reads chunk `i` from `grid.json` and evaluates all its parameter pairs in a single
Estimator call on Aer. Each task writes the objective values to `out/<id>.json`.

### Classical step
`collect.py` verifies that every chunk completed, merges the objective values, and writes
`result.json` with the landscape (`grid`) and its minimum (`best_point`). The objective is
the negative expected cut, so its minimum gives the largest estimated cut. If a task fails
or is missing, collect exits non-zero and records its ID in `manifest.json`.

### How to run
1. On a simulator (no Slurm needed), run
   `python patterns/02-batch-fan-out/run_local.py --root /tmp/hybrid-runs --chunk-size 5`.
2. On the Slurm testbed, run `patterns/02-batch-fan-out/submit.sh /shared/data/hybrid-runs 8`.

The pattern's `submit.sh` takes `CHUNK_SIZE` as its second argument. With `8` points per
task, the 16-point QAOA sweep creates 2 array tasks. The GHZ example's
`examples/array_fan_out/submit.sh` takes `NUM_TASKS` as its second argument, so `8` there
creates 8 array tasks.

### Tradeoffs
- One small status file per task: intended for hundreds to low thousands of tasks.
- The manifest entry for the `chunk` stage is updated only when `summarize` runs. Use
  `run.tasks("chunk")` to see live progress.
- A task cancelled while pending writes no file and counts as `missing`.
- Collect uses `afterany`, so it also runs after a failed or cancelled array. It then marks
  `chunk` `failed` in the manifest and exits non-zero instead of leaving it `pending`.
- A requeued task clears its prior provenance file and overwrites its own files; there is no attempt counter.

### Expected output
Each run creates a directory at `<root>/<run_id>/` with these files.

- `grid.json` stores the sweep points, chunk size, and `shape` as `[gamma_count, beta_count]`.
- `tasks/chunk/<id>.json` records each task's status.
- `tasks/chunk/<id>.provenance.json` records each task's provenance (`status`, backend/shots
  on success, or `error_message` with the exception class name on failure).
- `out/<id>.json` stores each task's objective values.
- `manifest.json` records the `chunk` and `collect` stages, including task counts and any
  failed or missing task IDs.
- `provenance.json` merges completed task provenance under `chunk.tasks` (failed-task
  records remain in their per-task files).
- `result.json` stores the landscape and minimum after successful collection.
- `logs/` holds Slurm job logs.

## Testing
The QAOA workflow is covered by `tests/test_patterns/02-batch-fan-out/test_array_fan_out.py`.
The GHZ example is covered by `tests/test_example_array_fan_out.py`, and `tests/test_library.py`
covers the shared array logic.

Both QAOA integration tests in `tests/test_slurm_chain_integration.py` passed on the Slurm
testbed using Aer. `test_job_array_fan_out` checks that all expected chunks finish, that
`result.json` contains a 4×4 grid, and that the best point is near `(π/2, π/8)`.
`test_collect_fails_when_chunk_statuses_are_missing` uses `--shots 0` and checks that
the collector runs, fails, records the missing chunk task IDs in `not_done`, and leaves
no `result.json`.
