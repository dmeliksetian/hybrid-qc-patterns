# Pattern: Batch fan-out

Status: **partly implemented.** The example (`examples/array_fan_out/`) runs a 16-point,
two-angle QAOA Max-Cut sweep locally on Aer. The Slurm job array still needs testbed validation.

## Problem
Run many independent quantum or simulator tasks (parameter points, circuits, seeds) as one
Slurm job array, then collect the results in a single step that knows whether every task
finished.

## Execution class
`hardware-eligible`: independent tasks need no session. The current example uses a local
Aer simulator only. See [docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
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

Tasks never write `manifest.json`. Each writes its own `tasks/chunk/<task>.json` through
`RunDir.stage("chunk", task=...)`, and the collect stage folds them with `RunDir.summarize`.
Rationale: [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

## Quantum step
Task `i` reads chunk `i` from `grid.json` and evaluates all its parameter pairs in a single
Estimator call on Aer. Each task writes the objective values to `out/<id>.json`.

## Classical step
`collect.py` verifies that every chunk completed, merges the objective values, and writes
`result.json` with the landscape (`grid`) and its minimum (`best_point`). If a task fails
or is missing, collect exits non-zero and records its ID in `manifest.json`.

## How to run
1. On a simulator (no Slurm needed), run
   `python examples/array_fan_out/run_local.py --root /tmp/hybrid-runs --chunk-size 5`.
2. On the Slurm testbed: `examples/array_fan_out/submit.sh /shared/data/hybrid-runs 8`

See `examples/array_fan_out/README.md`.

## Tradeoffs
- One small status file per task: intended for hundreds to low thousands of tasks.
- The manifest entry for the `chunk` stage is updated only when `summarize` runs. Use
  `run.tasks("chunk")` to see live progress.
- A task cancelled while pending writes no file and counts as `missing`.
- Collect uses `afterany`, so it also runs after a failed or cancelled array. It then marks
  `chunk` `failed` in the manifest and exits non-zero instead of leaving it `pending`.
- A requeued task overwrites its own file; there is no attempt counter.

## Expected output
Each run creates a directory at `<root>/<run_id>/` with these files.

- `grid.json` stores the sweep points and chunk size.
- `tasks/chunk/<id>.json` records each task's status.
- `out/<id>.json` stores each task's objective values.
- `manifest.json` records the `chunk` and `collect` stages, including task counts and any
  failed or missing task IDs.
- `result.json` stores the landscape and minimum after successful collection.
- `logs/` holds Slurm job logs.

TODO for mentee: record provenance per task (`provenance.record_stage` rewrites one shared
`provenance.json`, so it is not safe to call from parallel tasks as is; decide on a per-task
layout first).

## Testing
Implemented: `tests/test_example_array_fan_out.py` and the array tests in `tests/test_library.py`.
The testbed tests `test_job_array_fan_out` and `test_job_array_failed_tasks_are_recorded` in
`tests/test_slurm_chain_integration.py` have been written but not yet run on the testbed.

TODO for mentee: run those integration tests on the testbed and report the result.
