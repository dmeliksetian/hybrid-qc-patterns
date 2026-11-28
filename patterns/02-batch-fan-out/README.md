# Pattern: Batch fan-out

Status: **partly implemented.** The array mechanics and per-task status tracking exist, with a
generic example (`examples/array_fan_out/`). A realistic workload for the pattern does not.

## Problem
Run many independent quantum or simulator tasks (parameter points, circuits, seeds) as one
Slurm job array, then collect the results in a single step that knows whether every task
finished.

## Execution class
`hardware-eligible`: independent tasks need no session. The current example uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
Fan-out does not make quantum execution parallel: separately submitted jobs queue at the
provider. On hardware, put many circuits or parameter sets into **one job** (a multi-PUB job or
a parameter array), and use the Slurm array to split a large sweep into chunks, one job per
task. The array pays off for simulator runs, for heavy classical work per point, and for
isolating failures. See [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

A job array (`sbatch --array=0-N-1%K`, the `%K` capping concurrent tasks) followed by a collect
job with `--dependency=afterany:<array job>`, which starts once every task has ended, whatever
its exit code, so a failure is always recorded in the manifest and collect exits non-zero.
`submit.sh` creates the run directory, exports `RUN_DIR` and `NUM_TASKS`,
and chains both.

Tasks never write `manifest.json`: each writes its own `tasks/<stage>/<task>.json` through
`RunDir.stage(name, task=...)`, and the collect stage folds them with `RunDir.summarize`.
Rationale: [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

## Quantum step
Implemented (generic example): each task samples a GHZ circuit with its task id as seed and
writes `out/<task>.json`.

TODO for mentee: a realistic per-task workload. Proposed: a parameter sweep (for example a
two-angle QAOA or VQE-style landscape) where task `i` runs chunk `i` of a `grid.json` as one
multi-circuit job, on a simulator by default. Confirm the mapping with the mentor first.

## Classical step
Implemented (generic example): `collect.py` merges the counts and computes the GHZ weight into
`result.json`.

TODO for mentee: the merge or analysis for the realistic workload.

## How to run
1. On a simulator (no Slurm needed): run `work.py --run-dir <dir> --task <i>` for each task,
   then `collect.py --run-dir <dir> --num-tasks N`, in a run directory made with
   `RunDir.create(root, ["fanout", "collect"])`. There is no single local driver script yet.
2. On the Slurm testbed: `examples/array_fan_out/submit.sh /shared/data/hybrid-runs 8`

See `examples/array_fan_out/README.md`.

## Tradeoffs
- One small status file per task: intended for hundreds to low thousands of tasks.
- The manifest entry for the fan-out stage is updated only when `summarize` runs; use
  `run.tasks(stage)` to see live progress.
- A task cancelled while pending writes no file and counts as `missing`.
- Collect uses `afterany`, so it also runs after a failed or cancelled array; it then marks
  `fanout` `failed` in the manifest and exits non-zero instead of leaving it `pending`.
- A requeued task overwrites its own file; there is no attempt counter.

## Expected output
For the generic example, `<root>/<run_id>/` with `tasks/fanout/<i>.json` and `out/<i>.json` per
task, a manifest whose `fanout` entry has `tasks` counts, `result.json` with the merged counts,
and `logs/`. This example does not write `provenance.json`.

TODO for mentee: record provenance per task (`provenance.record_stage` rewrites one shared
`provenance.json`, so it is not safe to call from parallel tasks as is; decide on a per-task
layout first).

## Testing
Implemented: `tests/test_example_array_fan_out.py` and the array tests in `tests/test_library.py`.
The testbed tests `test_job_array_fan_out` and `test_job_array_failed_tasks_are_recorded` in
`tests/test_slurm_chain_integration.py` have been written but not yet run on the testbed.

TODO for mentee: run those integration tests on the testbed and report the result.
