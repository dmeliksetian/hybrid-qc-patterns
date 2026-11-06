# Example: two-stage chain

A minimal, generic sample of the chained-job idea in [docs/helpers.md](../../docs/helpers.md).
No SQD, no extra dependencies beyond `qiskit`.

1. `sample.py`: samples a GHZ circuit (qiskit `StatevectorSampler`), writes `samples.json`.
2. `postprocess.py`: reads `samples.json`, writes `result.json` (GHZ weight, parity).
3. `submit.py`: creates the run directory, then runs the stages locally or as a Slurm
   `afterok` chain.

The stages share only the run directory (`manifest.json`, `samples.json`, `result.json`,
`provenance.json`, `scripts/`, `logs/`), so each can be re-run alone.

## Run it

```bash
pip install -e .
# Local, no Slurm
python examples/two_stage_chain/submit.py --root /tmp/hybrid-runs
# Slurm testbed (root must be on the shared filesystem)
python examples/two_stage_chain/submit.py --root /shared/data/hybrid-runs --slurm
```

Expected: `result.json` with `ghz_weight` near 1.0 and `parity_expectation` equal to 1.0
for an even number of qubits (the default 4).

Execution class: hardware-eligible in spirit (no session), but this sample uses a local
statevector sampler only. See [docs/execution-classes.md](../../docs/execution-classes.md).
