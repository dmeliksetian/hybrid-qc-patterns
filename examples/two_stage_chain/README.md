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
# Slurm testbed (root must be on the shared filesystem; extra args go to sample.py)
examples/two_stage_chain/submit.sh /shared/data/hybrid-runs
PARTITION=normal examples/two_stage_chain/submit.sh /shared/data/hybrid-runs --shots 2048
```

Expected: `result.json` with `ghz_weight` near 1.0 and `parity_expectation` equal to 1.0
for an even number of qubits (the default 4).

Execution class: hardware-eligible in spirit (no session), but this sample uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).
