# Pattern 2 per-task provenance

**Status** — Draft for mentor review.

## Problem

Provenance records how a workflow step ran. `provenance.record_stage` reads and rewrites the entire
run-level `provenance.json`. If parallel workers read the same snapshot, the
last writer can erase the other updates. Each Pattern 2 worker also shares the
stage name `chunk`, so using that key alone would replace earlier task records
even with sequential writes.

## Per-task writes

Add `provenance.record_task_provenance(path, stage, task_id, **extra)` with a
required task ID. As with `record_stage`, callers pass `run.provenance_path`
as `path`. Its parent is the run directory used to locate the task file.
Build the provenance path with `run.task_path(stage, task_id).with_suffix(".provenance.json")`.
This replaces the status path's `.json` suffix and preserves its stage directory
and validated task ID. Each worker uses the atomic JSON writer to save the
record returned by `provenance.collect(**extra)` to its own
`tasks/<stage>/<id>.provenance.json`. On success, the worker writes the record
with `status: "done"` after writing its output and before marking the task
`done`. As with `record_stage`, extra fields supplied by the caller are optional.

## Merge and output

Today, the collect job calls `RunDir.summarize(stage, expected)` after the array
finishes. It reads each expected task's status file by ID, counts the outcomes,
and records the stage status in `manifest.json`.

Extend that loop so the merged `provenance.json` contains only available records
for expected tasks whose status file says `done`. Use the stem of the validated
status path as the map key. Both `"007"` and `7` resolve to `7.json` and appear
under `provenance["chunk"]["tasks"]["7"]`.

The collector replaces only `provenance[stage]["tasks"]` and atomically writes
the updated document, preserving sibling fields and other stages. Schedule all
writers to the run's `provenance.json` one at a time, including collectors for
different stages and calls to `record_stage`. Concurrent writers could each
replace the file using a copy read before the other writer's update.

`RunDir.tasks(stage)` currently reads every file matching `*.json` for live
status reporting. Filter those paths before reading them so that only stems
made of ASCII digits qualify. This includes `3.json` and excludes
`3.provenance.json`.

## Failures and retries

When the worker handles a task failure, it writes to the same per-task path
with `status: "failed"` before marking the task failed. It includes an optional
`error_message` with a short, sanitized description when one is available.
Keeping the error alongside the execution environment lets someone debugging
the failure use the task ID to see what went wrong and compare the environment
with those of completed tasks.

At the start of a retry, clear the previous provenance file for that task ID
so it cannot be mistaken for the current attempt's record if the worker exits
before writing one. A repeated summary rebuilds the array's map from the current
task files. Some workers, including the current Pattern 2 worker, record task
status without writing a provenance file. The collector still counts a task
marked `done` as complete.

If there are no provenance records to merge, clear any previously published
task map to `{}` so stale records disappear. If the stage never had a task map,
skip the write.

On partial failure, publish the available records for completed tasks and keep
failed-task records in their per-task files. Then mark the array stage failed
in the manifest and raise as today.

## Verification

- Start many worker subprocesses in one run directory. Once all are ready,
  release them with a shared start signal. Give each task a distinct marker,
  check every exit code, then summarize. Assert the exact mapping of task IDs
  to markers, including a sparse ID supplied as `"007"`. Check that an existing
  serial stage and a sibling field on the array stage both survive.
- Summarize a run where every worker recorded `done` without writing task
  provenance. Verify that every task counts as complete and the collector
  skips creating `provenance.json`.
- After a successful task fails on retry, verify that its per-task record says
  `failed` and includes the error message when available. Run `summarize` again
  and verify that the merged map omits that task. If it was the only task, the
  map should be `{}`.
- Check that failed and missing tasks still make `summarize` raise, that the
  merged file includes available records for completed tasks on partial
  failure, and that `RunDir.tasks()` lists only status files.
- Run Pattern 2 locally and verify that the collector produces the merged
  provenance. Document the approved layout and usage in `docs/helpers.md`.
