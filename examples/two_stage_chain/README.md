# Example: two-stage chain

A minimal, generic sample of the chained-job idea in [docs/helpers.md](../../docs/helpers.md).
No SQD, no extra dependencies beyond `qiskit`.

1. `sample.py`: samples a GHZ circuit (qiskit `StatevectorSampler`), writes `samples.json`.
2. `postprocess.py`: reads `samples.json`, writes `result.json` (GHZ weight, parity).
3. `sample.sbatch`, `postprocess.sbatch`: the Slurm job scripts. Plain files; edit
   resources, modules and environment directly.
4. `submit.sh`: creates the run directory, submits `sample.sbatch`, then
   `postprocess.sbatch` with `--dependency=afterok` so it starts only if sample succeeded.
5. `run_local.py`: same two stages run in order in the current environment, no Slurm.

The stages share only the run directory (`manifest.json`, `samples.json`, `result.json`,
`provenance.json`, `logs/`), so each can be re-run alone.

## Run it

```bash
pip install -e .
# Local, no Slurm
python examples/two_stage_chain/run_local.py --root /tmp/hybrid-runs
# Slurm testbed (root must be on the shared filesystem; extra args go to sample.py).
# A relative root is taken relative to your current directory.
examples/two_stage_chain/submit.sh /shared/data/hybrid-runs
PARTITION=normal examples/two_stage_chain/submit.sh /shared/data/hybrid-runs --shots 2048
```

## The same chain by hand

`submit.sh` only automates these steps. Run them once on the login node to see what it does
(from the repository root, with `/shared/pyenv` active):

```bash
cd examples/two_stage_chain
# 1. Create the run directory (manifest.json and logs/) and export its path for both jobs.
export RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir \
    new /shared/data/hybrid-runs sample postprocess)
# 2. Submit stage 1 and keep its job id.
A=$(sbatch --parsable --output="$RUN_DIR/logs/%j-sample.out" sample.sbatch)
# 3. Submit stage 2 to start only if stage 1 exits 0; cancel it if stage 1 fails.
sbatch --dependency=afterok:$A --kill-on-invalid-dep=yes \
    --output="$RUN_DIR/logs/%j-postprocess.out" postprocess.sbatch
```

Why these cannot live in the `.sbatch` files: `#SBATCH` lines do not expand variables, so
the log path inside `$RUN_DIR` must be given on the command line; Slurm does not create the
log directory, so the run directory must exist before the first `sbatch`; and the second job
needs the first job's id. Watch the chain with `squeue --me` and `cat "$RUN_DIR/manifest.json"`.

Expected: `result.json` with `ghz_weight` near 1.0 and `parity_expectation` equal to 1.0
for an even number of qubits (the default 4).

Execution class: hardware-eligible in spirit (no session), but this sample uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).
