# Pattern: Variational loop

Status: **single-allocation Slurm workload implemented and verified on the testbed; chained jobs planned.**
Design: [docs/pattern-04-design.md](../../docs/pattern-04-design.md).
`optimize.py`, `run_local.py`, and `state.py` implement the checkpointed local loop using
`checkpoint.atomic_write_json` / `read_json`. `optimize.sbatch` and `submit.sh` run the loop in
one Slurm allocation and support resuming from `checkpoint.json`, verified on
`slurm-qiskit-cluster v0.3.1`. Chained jobs are planned for a follow-up.

## Problem
An optimizer calls the quantum step many times, each call depending on the previous result.
The pattern should show how to run that on Slurm.

## Execution class
`hardware-eligible`: no Qiskit Runtime session is needed, because the optimizer supplies all
parameters for each independent Estimator call. The current implementation runs locally on Aer
with the `FakeManilaV2` noise model; a future hardware run can submit each iteration as a
standalone job (each potentially incurring a separate QPU queue wait). See
[docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
The current implementation runs the whole loop in **one Slurm allocation** with per-iteration
checkpointing:

- `submit.sh` creates the run directory under `ROOT`, atomically writes the initial
  `checkpoint.json` (iteration `0`), exports `RUN_DIR`, and submits `optimize.sbatch` with
  `--job-name="optimize-$(basename "$RUN_DIR")"` and `--dependency=singleton` so Slurm
  serializes jobs for the same run directory (only one writer at a time; no `--export` flag,
  which crashes `slurmd` on the testbed).
- `optimize.sbatch` activates `/shared/pyenv`, sets `PYTHONPATH`, and runs
  `exec python -u optimize.py --run-dir "$RUN_DIR"` so Slurm's `SIGTERM` on timeout or `scancel`
  reaches Python directly and `RunDir.stage("optimize")` records the failure in `manifest.json`.
- `submit.sh --resume RUN_DIR` validates the existing run directory and `checkpoint.json`, then
  resubmits `optimize.sbatch` with the same per-run `--job-name` and `--dependency=singleton` to
  continue from the last completed iteration. It does not reject a `manifest.json` left at
  `running` (for example after `SIGKILL`/OOM), and duplicate `--resume` calls queue behind each
  other instead of running concurrently.

Chained jobs with checkpoints between blocks are planned for a later follow-up and comparison.

## Quantum step
Implemented in `optimize.py` using Pattern 2's Estimator setup
(`qiskit_ibm_runtime.executor_estimator.Estimator` on `AerSimulator.from_backend(FakeManilaV2())`,
preset pass-manager transpilation seeded with `seed`, `SparsePauliOp("Z").apply_layout(qc.layout)`,
and `default_shots=256`).

Each iteration prepares `Ry(theta)|0⟩` and evaluates `theta`, `theta + π/2`, and `theta − π/2`
in one parameter-array Estimator call to estimate the expectation of `Z`. Before every call,
`optimize.py` sets `estimator.options.simulator.seed_simulator = seed + completed_iterations`
(a seed passed only to `AerSimulator.from_backend(...)` is overwritten by the local executor).

## Classical step
Implemented in `optimize.py` and `state.py`, running in the same process as the quantum step:

- On startup, reads `checkpoint.json` with `checkpoint.read_json` and validates `run_id`,
  schema, workload settings, iteration count, and optimizer state.
- Computes the parameter-shift gradient `0.5 * (E(theta + π/2) - E(theta - π/2))` and updates
  `next_theta = theta - step_size * gradient` (default `step_size=0.4`, starting at `1.0` rad
  for `12` iterations).
- After each iteration, writes `checkpoint.json` atomically with `checkpoint.atomic_write_json`
  (including `last` and `best`).
- When the run finishes, writes `result.json` atomically with `completed_iterations`, `last`,
  and `best`.

## How to run

### Local (no Slurm)
Create a run directory, write the initial `checkpoint.json`, and run the loop inside
`run.stage("optimize")`:

```bash
python patterns/04-variational-loop/run_local.py --root /tmp/hybrid-runs
```

Optional flags: `--run-id`, `--shots`, `--seed`, `--max-iterations`, `--step-size`, and
`--initial-theta`.

To resume an existing run directory from its checkpoint:

```bash
python patterns/04-variational-loop/optimize.py --run-dir /tmp/hybrid-runs/<run_id>
```

### Slurm testbed
Commands assume the `slurm-qiskit-cluster` **v0.3.1** testbed with this repo synced under
`/shared/data/<checkout>` (see [docs/testing-on-the-testbed.md](../../docs/testing-on-the-testbed.md)).
Open a shell on the login node:

```bash
podman exec -it login bash
source /shared/pyenv/bin/activate
cd /shared/data/<checkout>
```

`submit.sh` reads optional environment variables `PARTITION` (default `normal`), `MAX_ITERATIONS`
(default `12`, new runs only), and `RUN_ID` (default UTC timestamp, new runs only). Any extra
arguments are forwarded to `sbatch` before `optimize.sbatch` (for example `--time=00:01:00`).

#### Full run to completion
```bash
bash patterns/04-variational-loop/submit.sh /shared/data/hybrid-runs
```

`submit.sh` prints `run dir: <path>` and `optimize job: <job_id>`. Monitor and inspect the
finished run:

```bash
squeue --me
sacct -X -S now-10minutes -j <job_id> --format=JobID,State,ExitCode
cat <run_dir>/manifest.json
cat <run_dir>/checkpoint.json
cat <run_dir>/result.json
cat <run_dir>/provenance.json
```

#### Time-limited run and resume
Slurm's minimum `--time` limit is 1 minute, while 12 iterations finish in seconds. Use a larger
`MAX_ITERATIONS` (for example `600`) so the job hits `--time=00:01:00` partway through:

```bash
# Uninterrupted baseline
MAX_ITERATIONS=600 RUN_ID=vqe-full \
  bash patterns/04-variational-loop/submit.sh /shared/data/hybrid-runs

# Time-limited run
MAX_ITERATIONS=600 RUN_ID=vqe-timed \
  bash patterns/04-variational-loop/submit.sh /shared/data/hybrid-runs --time=00:01:00
```

Once `sacct` reports `TIMEOUT` for the timed job, confirm `manifest.json` records `optimize` as
`failed` with `"terminated by signal 15 (SIGTERM)"`, `checkpoint.json` holds the last completed
iteration (`0 < completed_iterations < 600`), and `result.json` does not exist yet:

```bash
sacct -X -S now-10minutes -j <timed_job_id> --format=JobID,State,ExitCode
cat /shared/data/hybrid-runs/vqe-timed/manifest.json
cat /shared/data/hybrid-runs/vqe-timed/checkpoint.json
ls /shared/data/hybrid-runs/vqe-timed/result.json   # expected: No such file or directory
```

Resume from the checkpoint (do not set `MAX_ITERATIONS` or `RUN_ID` with `--resume`), wait for
`COMPLETED`, and verify `result.json` matches the uninterrupted run:

```bash
bash patterns/04-variational-loop/submit.sh --resume /shared/data/hybrid-runs/vqe-timed
sacct -X -S now-10minutes -j <resume_job_id> --format=JobID,State,ExitCode
diff -u /shared/data/hybrid-runs/vqe-full/result.json \
        /shared/data/hybrid-runs/vqe-timed/result.json
```

#### Integration tests
Run the automated Pattern 4 integration tests on the login node:

```bash
PYTHONPATH=src pytest -v -m integration tests/test_slurm_chain_integration.py -k variational_loop
```

Set `HYBRID_P04_TIMEOUT_ITERATIONS` (default `600`) to tune the iteration count so the timed run
exceeds `--time=00:01:00` without hitting the per-job polling timeout (`180` s).

## Tradeoffs
TODO for mentee: latency per iteration, queue behaviour between chained jobs, checkpoint
format and failure recovery, measured on the testbed.

## Expected output
Each run creates a directory `<root>/<run_id>/` containing:

- `checkpoint.json`: the optimizer state updated atomically after each iteration (`completed_iterations`, `next_theta`, `last`, `best`, `converged`, and workload settings).
- `result.json`: final summary with `completed_iterations`, `last`, and `best`.
- `manifest.json`: status and timing for the `optimize` stage.
- `provenance.json`: provenance record for the `optimize` stage, including `backend`, `seed`, and `shots`.
- `logs/`: directory for Slurm job logs.

With the default settings (`shots=256`, `seed=42`, `max_iterations=12`, `step_size=0.4`,
`initial_theta=1.0`), the run completes 12 iterations and both `last` and `best` converge near
`theta ≈ π` and `energy ≈ −1`. Energies can be slightly below `−1` (the default run gives about
`−1.007`) because of the Estimator's default readout-error mitigation.

## Testing
Unit tests in `tests/test_patterns/04-variational-loop/test_variational_loop.py` cover:

- Checkpoint validation, stop-and-resume equivalence, fixed-seed convergence on Aer,
  per-iteration seeding, and provenance recording.
- `optimize.sbatch` headers and `submit.sh` behavior against a fake `sbatch` (initial checkpoint
  written before submission, per-run `--job-name` and `--dependency=singleton` flags, default and
  custom env/flag forwarding including multi-token and spaced flags, `sbatch` failure propagation,
  relative paths and paths with spaces, `--resume` recovery including runs left as `running`, and
  rejection of invalid CLI args, env vars, and run directories).

Integration tests in `tests/test_slurm_chain_integration.py` (marked `@pytest.mark.integration`):

- `test_variational_loop_completes`: submits the default 12-iteration run via `submit.sh`, waits
  for `COMPLETED`, and checks `manifest.json`, `checkpoint.json`, `result.json`, and
  `provenance.json`.
- `test_variational_loop_timeout_resumes_to_same_result`: runs an uninterrupted baseline and a
  `--time=00:01:00` job with matching `RUN_ID` and `MAX_ITERATIONS` (default `600`), verifies
  `TIMEOUT` with `SIGTERM` recorded in `manifest.json` and a partial checkpoint without
  `result.json`, then resumes via `--resume` and asserts `checkpoint.json` and `result.json` match
  the uninterrupted run.
- `test_variational_loop_double_resume_serializes`: cancels a held initial job, sets
  `manifest.json` to `running` (simulating `SIGKILL`/OOM), submits `--resume` twice, and verifies
  both jobs complete sequentially (`job2.Start >= job1.End`), `manifest.json` ends `done`, and
  `checkpoint.json`/`result.json` match a finished 12-iteration run.

All three integration tests passed on `slurm-qiskit-cluster v0.3.1` using Aer (Python 3.12.16,
pytest 9.0.2, Qiskit 2.6.2, Aer 0.18.2, `qiskit-ibm-runtime` 0.52.1):
`test_variational_loop_completes` in `6.49s`,
`test_variational_loop_timeout_resumes_to_same_result` in `288.28s`, and
`test_variational_loop_double_resume_serializes` in `8.90s` (`303.71s` total).
