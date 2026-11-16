# Architecture

How the pieces of `hybrid_patterns` fit together. Terms in *italics* are in the
[glossary](glossary.md). The code is in [`src/hybrid_patterns/`](../src/hybrid_patterns/).

## The one idea

Chained Slurm jobs share nothing in memory. They agree on one *run directory* on a *shared
filesystem*. Each job reads what the previous one wrote and writes its own output, so any stage
can be re-run on its own. Everything below is about keeping that directory trustworthy.

| Piece | File | Job |
|---|---|---|
| `RunDir` | [`rundir.py`](../src/hybrid_patterns/rundir.py) | creates the run directory, tracks each stage's status in the *manifest* |
| `RunDir.stage` | [`rundir.py`](../src/hybrid_patterns/rundir.py) | wraps a stage body: `running`, then `done` or `failed` (also on *SIGTERM*) |
| per-task files | [`rundir.py`](../src/hybrid_patterns/rundir.py) | one status file per *array task*, so parallel tasks never share a writer |
| `RunDir.summarize` | [`rundir.py`](../src/hybrid_patterns/rundir.py) | folds the per-task files into one manifest entry, once, in the *collect stage* |
| `checkpoint` | [`checkpoint.py`](../src/hybrid_patterns/checkpoint.py) | *atomic write* and read of JSON, so a half-written file is never read |
| `provenance` | [`provenance.py`](../src/hybrid_patterns/provenance.py) | records versions, backend and job ids next to the results |

`retry.with_backoff` ([`retry.py`](../src/hybrid_patterns/retry.py)) is separate: it retries a
flaky call, such as submitting to a *QPU*, with growing waits.

## A two-stage chain

Code: [`examples/two_stage_chain/`](../examples/two_stage_chain/). `submit.sh` creates the run
directory and submits both *jobs*; `afterok` makes the second wait for the first.

```
 submit.sh
   |  RunDir.create(root, ["sample", "postprocess"])
   v
 <root>/<run_id>/                       (on the shared filesystem)
   manifest.json   sample: pending   postprocess: pending
   logs/
   |
   |  sbatch sample.sbatch                       RUN_DIR is exported to the job
   v
 sample.py     with run.stage("sample"):          manifest: sample running
                 atomic_write_json(samples.json)
                 record_stage(provenance.json, "sample")
               (end of block)                     manifest: sample done
   |
   |  sbatch --dependency=afterok:<sample job> postprocess.sbatch
   v                  (starts only if sample exited 0)
 postprocess.py with run.stage("postprocess"):
                 read_json(samples.json)
                 atomic_write_json(result.json)
                 record_stage(provenance.json, "postprocess")
                                                  manifest: postprocess done
```

Walk-through:

1. `RunDir.create` makes the directory and `logs/` (Slurm does not create the folder of
   `--output`) and writes `manifest.json` with every stage `pending`. It refuses to reuse an
   existing run id.
2. Each stage opens the directory with `RunDir(path)`, where `path` comes from the exported
   `RUN_DIR`. Stages share only that path.
3. `run.stage(name)` marks the stage `running`. If the body finishes, it marks `done`. If the body
   raises, or Slurm sends SIGTERM, it marks `failed` with an `error` and the process exits
   non-zero. That non-zero exit is what makes `afterok` keep the next job from starting.
4. Outputs go through `atomic_write_json`, so a job killed mid-write leaves the old file intact.
5. `provenance.record_stage` adds an entry for that stage to `provenance.json`; each stage owns
   its own key.

## A job array

Code: [`examples/array_fan_out/`](../examples/array_fan_out/). Design and reasoning:
[`pattern-02-design.md`](pattern-02-design.md).

```
 submit.sh
   |  RunDir.create(root, ["fanout", "collect"])
   v
 <root>/<run_id>/
   manifest.json   fanout: pending   collect: pending
   |
   |  sbatch --array=0-N-1 work.sbatch
   v
 task 0        task 1        ...        task N-1       (run in parallel)
 work.py       work.py                  work.py
  with run.stage("fanout", task=i):
     writes   out/<i>.json
     status   tasks/fanout/<i>.json     <- each task writes only its own files
   |
   |  sbatch --dependency=afterany:<array job> collect.sbatch
   v                  (runs once every task has ended, whatever the outcome)
 collect.py    with run.stage("collect"):
                 run.summarize("fanout", expected=N)
                    reads tasks/fanout/0.json ... N-1.json
                    all done  -> manifest: fanout done   (with counts)
                    otherwise -> manifest: fanout failed (with the ids), raise
                 merge out/*.json -> result.json
```

Walk-through:

1. Parallel tasks must not edit `manifest.json`: it is read, changed and rewritten whole, so
   two tasks at once would overwrite each other's update. Instead, `run.stage(name, task=i)` writes
   only `tasks/<stage>/<i>.json`. Each file has exactly one writer, and each write is atomic.
2. The collect job runs once, after the array. `summarize` reads each expected task's file
   directly (not a directory listing, which can lag on a shared filesystem). A task with no file
   counts as missing.
3. `summarize` is the only writer of the `fanout` entry in the manifest: `done` with counts if all
   tasks are done, otherwise `failed` with the ids that are not. On failure it raises, so the
   collect job exits non-zero and nothing is merged.
4. `afterany` (not `afterok`) is deliberate: the collect job still runs after a failed task, so the
   failure gets recorded in the run directory instead of the manifest staying `pending`.

## Where to read more

- [`helpers.md`](helpers.md): how to use each piece.
- [`pattern-01-design.md`](pattern-01-design.md) and [`pattern-02-design.md`](pattern-02-design.md):
  the designs, and what is still open.
- [`glossary.md`](glossary.md): the terms.
