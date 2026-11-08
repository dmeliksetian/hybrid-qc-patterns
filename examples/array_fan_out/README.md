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

Execution class: hardware-eligible in spirit (no session), but this example uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).

## Limits

`collect.py` reads `out/0.json ... out/N-1.json`, so task ids must be `0..N-1`; sparse ids such
as `--array=1-10` are not supported by the example (`RunDir.summarize` itself supports them).
To adapt it, pass the id list to `summarize("fanout", expected=ids)` and read the matching
`out/<id>.json` files instead of `range(N)`.
