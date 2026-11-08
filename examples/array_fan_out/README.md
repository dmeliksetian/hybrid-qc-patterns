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
examples/array_fan_out/submit.sh /shared/data/hybrid-runs 8 --shots 512
```

Execution class: simulator only (local statevector sampler).
