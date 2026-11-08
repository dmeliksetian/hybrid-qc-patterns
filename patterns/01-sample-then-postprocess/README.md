# Pattern: Sample, then post-process

Status: **partly implemented.** The chaining mechanics exist as a generic example
(`examples/two_stage_chain/`, GHZ sampling then simple statistics). The SQD workload is
specified in [docs/pattern-01-design.md](../../docs/pattern-01-design.md) but not implemented.

## Problem
A QPU (or simulator) produces samples once, and a large classical job consumes them
(for example SQD-style configuration recovery and subspace diagonalization). The two steps
need different resources, so they run as two chained Slurm jobs that share only a run
directory on a shared filesystem. Each stage can be re-run on its own.

## Execution class
`hardware-eligible`: no Runtime session, so it can run on a simulator first and then on
hardware in job or batch mode. See [docs/execution-classes.md](../../docs/execution-classes.md).
The current example uses a local statevector sampler only.

## Slurm mechanism
A dependency chain: `sample.sbatch` first, then `postprocess.sbatch` submitted with
`--dependency=afterok:<sample job> --kill-on-invalid-dep=yes`, so postprocess starts only if
sample exited 0 and is cancelled otherwise. `submit.sh` does the chaining and exports
`RUN_DIR`. Job scripts are plain hand-written `.sbatch` files.

## Quantum step
Implemented (generic example): sample a GHZ circuit with `StatevectorSampler`; counts cross
into `samples.json`.

TODO for mentee: the SQD workload's sampling step (stand-in circuit on a 6-orbital SIAM,
optional Aer noise, `HYBRID_BACKEND` selection, QPU submit wrapped in `retry.with_backoff`).

## Classical step
Implemented (generic example): compute GHZ weight and parity from the counts into
`result.json`.

TODO for mentee: SQD post-processing with `qiskit-addon-sqd` (configuration recovery,
subspace diagonalization) producing an energy estimate, subspace dimension and iterations.

## How to run
1. On a simulator (no Slurm needed), generic example:
   `python examples/two_stage_chain/run_local.py --root /tmp/hybrid-runs`
2. On the Slurm testbed, generic example, with the root on the shared filesystem:
   `examples/two_stage_chain/submit.sh /shared/data/hybrid-runs`

See `examples/two_stage_chain/README.md` and [docs/testing-on-the-testbed.md](../../docs/testing-on-the-testbed.md).
The SQD version has no run instructions yet.

## Tradeoffs
- The only coupling between stages is the run directory, so there is no in-memory state to
  lose, and a failed postprocess can be re-submitted alone.
- `afterok` blocks postprocess if sample fails; stages mark `failed` in `manifest.json`,
  including when Slurm sends SIGTERM (`RunDir.stage`).
- A duplicate submit is refused by `sample.py` unless `--force` is given.
- The run directory must be visible on every node (on the testbed, under `/shared`).

## Expected output
For the generic example, a run directory `<root>/<run_id>/` with `manifest.json` (both stages
`done`), `samples.json`, `result.json` (`ghz_weight` near 1.0), `provenance.json` and `logs/`.

TODO for mentee: the expected `result.json` for the SQD workload (energy estimate, subspace
dimension, iterations).

## Testing
Implemented: `tests/test_example_two_stage_chain.py` (local run, overwrite refusal, `submit.sh`
against a fake `sbatch`) and an integration test in `tests/test_slurm_chain_integration.py`.

TODO for mentee: unit test of SQD sample plus postprocess in-process on a tiny system via
Aer, asserting the variational bound rather than tight accuracy.
