# Example: job-array fan-out

Fan out N independent tasks as a Slurm job array, then collect. Demonstrates per-task status
files (no shared writer) from [docs/pattern-02-design.md](../../docs/pattern-02-design.md).

1. `work.py` / `work.sbatch`: one array task; samples a GHZ circuit with seed = task id,
   writes `out/<task>.json`. Status goes to `tasks/fanout/<task>.json` via
   `run.stage("fanout", task=...)`; the manifest is not touched.
2. `collect.py` / `collect.sbatch`: runs `afterany` on the whole array, so it always runs. `run.summarize(...)`
   folds the task files into the manifest and, if any task is failed or missing, marks the
   stage `failed` and exits non-zero,
   then the counts are merged into `result.json`.
3. `submit.sh ROOT [NUM_TASKS] [work.py args...]`: creates the run directory and chains both.

```bash
# Root on the shared filesystem; a relative root is taken relative to your current directory.
examples/array_fan_out/submit.sh /shared/data/hybrid-runs 8 --shots 512
```

## The same fan-out by hand

`submit.sh` only automates these steps. Run them once on the login node to see what it does
(from the repository root, with `/shared/pyenv` active):

```bash
cd examples/array_fan_out
# 1. Create the run directory (manifest.json and logs/); export what the jobs read.
export NUM_TASKS=8
export RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir \
    new /shared/data/hybrid-runs fanout collect)
# 2. Submit the array: tasks 0..NUM_TASKS-1, at most 4 running at once; keep its job id.
W=$(sbatch --parsable --array=0-$((NUM_TASKS - 1))%4 \
    --output="$RUN_DIR/logs/%A_%a-work.out" work.sbatch)
# 3. Submit collect to run once every task has ended, whatever the outcome.
sbatch --dependency=afterany:$W --output="$RUN_DIR/logs/%j-collect.out" collect.sbatch
```

`%A` is the array's job id and `%a` the task id, so each task gets its own log. `afterany` on
the array waits for every task, success or not; `collect` then decides, through
`summarize`, whether the stage succeeded. `--time` in `work.sbatch` limits each task, not the
whole array. Watch progress with `squeue --me` and `ls "$RUN_DIR/tasks/fanout"`.

Execution class: hardware-eligible in spirit (no session), but this example uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).

## Limits

`collect.py` reads `out/0.json ... out/N-1.json`, so task ids must be `0..N-1`; sparse ids such
as `--array=1-10` are not supported by the example (`RunDir.summarize` itself supports them).
To adapt it, pass the id list to `summarize("fanout", expected=ids)` and read the matching
`out/<id>.json` files instead of `range(N)`.
