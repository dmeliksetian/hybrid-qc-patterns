# Pattern: Sample, then post-process

Status: **implemented for simulator and SQD post-processing.** Chained Slurm scripts, 
local execution, SIAM Hamiltonian generation, brickwork circuit sampling (`HYBRID_BACKEND`,
defaulting to `aer`), and SQD configuration recovery + SCI post-processing are in place.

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
Implemented in `sampling.py` and `sample.py`: builds a seeded, particle-number-conserving
XX+YY brickwork circuit for the SIAM model, selects the backend via `HYBRID_BACKEND`
(`aer` by default; `"ibm-quantum-compute-service"` transpiles to ISA for the selected QRMI
backend, constructs `ExecutorSampler(backend, options={"default_shots": shots})`, and wraps
job submission in bounded `with_backoff` retries on transient errors), writes `samples.json`,
and records `num_layers`, `noise_prob`, backend name, and QPU `job_id` in `provenance.json`.

## Classical step
Implemented in `hamiltonian.py`, `sqd_postprocessing.py` and `postprocessing.py`: builds the
SIAM integrals/exact reference energy, runs `run_sqd_postprocess` (`qiskit-addon-sqd`) to
iteratively refine orbital occupancies and diagonalize subsampled CI subspace, writes
`result.json`, and records stage provenance.

## Optional SQD job-array fan-out (`--fanout`)

Pass `--fanout` to `submit.sh` (or `run_local.py`) to run SQD iterations across Slurm
job arrays (`iter-1-prepare`, `iter-<k>-batch` arrays, and `iter-<k>-reduce` stages)
while keeping the single-job `postprocess` path as the default.

## How to run
1. Locally on a simulator without fanout (no Slurm needed):
   ```bash
   python patterns/01-sample-then-postprocess/run_local.py --root /tmp/hybrid-runs
   ```
2. Locally on a simulator with fanout (no Slurm needed):
   ```bash
   python patterns/01-sample-then-postprocess/run_local.py --root /tmp/hybrid-runs --fanout
   ```
3. On the Slurm testbed, with the root on the shared filesystem:
   ```bash
   patterns/01-sample-then-postprocess/submit.sh /shared/data/hybrid-runs
   ```
4. On the Slurm testbed, with the root on the shared filesystem and fanout:
   ```bash
   patterns/01-sample-then-postprocess/submit.sh /shared/data/hybrid-runs --fanout
   ```
5. On the Slurm testbed with QPU, with the root on the shared filesystem:
   ```bash
   HYBRID_BACKEND=ibm-quantum-compute-service QPU_PARTITION=quantum QPU_GRES=qpu:1 QPU_NAME=<qpu> \
   patterns/01-sample-then-postprocess/submit.sh /shared/data/hybrid-runs
   ```
6. On the Slurm testbed with QPU, with the root on the shared filesystem:
   ```bash
   HYBRID_BACKEND=ibm-quantum-compute-service QPU_PARTITION=quantum QPU_GRES=qpu:1 QPU_NAME=<qpu> \
   patterns/01-sample-then-postprocess/submit.sh /shared/data/hybrid-runs --fanout
   ```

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
`tests/test_patterns/01-sample-then-postprocess/test_sqd_fanout.py` containing unit and integration tests for fanout option.

Integration test on Slurm testbed passed using Aer. SQD `energy` is near -4.27155 against
`exact_energy` near -10.87028 when `subspace_dim` is 25, `num_orbitals` is 6, and
`num_iterations` is 3 (no noise_prob is passed as argument). 
This gap is expected (not a bug) because the example uses a shallow brickwork 
circuit (`num_layers=2`) with limited state-preparation depth and subspace
coverage relative to the full FCI ground state.
On hardware, the measured SQD energy can be lower than Aer's because noise spreads
the shots over more configurations, which grows the SQD subspace, not because the 
hardware prepared a better state.