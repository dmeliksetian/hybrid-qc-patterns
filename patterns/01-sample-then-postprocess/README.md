# Pattern: Sample, then post-process

Status: **implemented for simulator and SQD post-processing.** Chained Slurm scripts, 
local execution, SIAM Hamiltonian generation, brickwork circuit sampling (`HYBRID_BACKEND`,
defaulting to `aer`), and SQD configuration recovery + SCI post-processing are in place.
End-to-end Slurm testbed execution and QPU hardware validation remain to be verified on the
testbed.

## Problem
A QPU (or simulator) produces samples once, and a large classical job consumes them
(for example SQD-style configuration recovery and subspace diagonalization). The two steps
need different resources, so they run as two chained Slurm jobs that share only a run
directory on a shared filesystem. Each stage can be re-run on its own.

## Execution class
`hardware-eligible`: no Runtime session, so it can run on a simulator first and then on
hardware in job or batch mode (`ExecutorSampler` from `qrmi.primitive.ibm` when 
`HYBRID_BACKEND=ibm-quantum-compute-service`). See [docs/execution-classes.md](../../docs/execution-classes.md).
By default (`HYBRID_BACKEND=aer`), sampling runs locally on Aer and post-processing runs
strictly on sampled counts.

## Slurm mechanism
A dependency chain: `sample.sbatch` first, then `postprocess.sbatch` submitted with
`--dependency=afterok:<sample job> --kill-on-invalid-dep=yes`, so postprocess starts only if
sample exited 0 and is cancelled otherwise. `submit.sh` does the chaining and exports
`RUN_DIR`. Job scripts are plain hand-written `.sbatch` files.

## Quantum step
Implemented in `sampling.py` and `sample.py`: build a seeded, particle-number-conserving
XX+YY brickwork circuit for the SIAM model, selects the backend via `HYBRID_BACKEND`
(`aer` by default; `"ibm-quantum-compute-service"` via `ExecutorSampler` with 
`default_shots` set explicitly), writes `sample.json`, and records stage provenance.

## Classical step
Implemented in `hamiltonian.py`, `sqd_postprocessing.py` and `postprocessing.py`: builds the
SIAM integrals/exact reference energy, runs `run_sqd_postprocess` (`qiskit-addon-sqd`) to
iteratively refine orbital occupancies and diagonalize subsampled CI subspace, writes
`result.json`, and records stage provenance.

## How to run
1. Locally on a simulator (no Slurm needed):
   `python patterns/01-sample-then-postprocess/run_local.py --root /tmp/hybrid-runs`
2. On the Slurm testbed, with the root on the shared filesystem:
   `patterns/01-sample-then-postprocess/submit.sh /shared/data/hybrid-runs`

## Tradeoffs
- The only coupling between stages is the run directory, so there is no in-memory state to
  lose, and a failed postprocess can be re-submitted alone.
- `afterok` blocks postprocess if sample fails; stages mark `failed` in `manifest.json`,
  including when Slurm sends SIGTERM (`RunDir.stage`).
- A duplicate submit is refused by `sample.py` unless `--force` is given.
- The run directory must be visible on every node (on the testbed, under `/shared`).

## Expected output
A run directory `<root>/<run_id>/` containing:
- `manifest.json` records the `sample` and `postprocess` stages status and run time information. 
- `samples.json` stores counts from the sampling.
- `result.json` stores SQD `energy` and `exact_energy` recorded.
- `provenance.json` records both tasks provenance.
- `logs/` holds Slurm job logs.


## Testing
Implemented: `tests/test_patterns/01-sample-then-postprocess/test_chain.py` (local run, overwrite refusal, `submit.sh`
against a fake `sbatch`) and an integration test in `tests/test_patterns/01-sample-then-postprocess/test_sqd_integration.py`.

Integration test on Slurm testbed passed using Aer. SQD `energy` is near -4.27155, `exact_energy` is near -10.87028 when 
`subspace_dim` is 25, `num_orbitals` is 6, and `num_iterations` is 3.