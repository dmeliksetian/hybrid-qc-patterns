# Pattern: Variational loop

Status: **local simulator workload implemented; Slurm scripts planned.**
Design: [docs/pattern-04-design.md](../../docs/pattern-04-design.md).
`optimize.py`, `run_local.py`, and `state.py` implement the checkpointed local loop using
`checkpoint.atomic_write_json` / `read_json`. Slurm job scripts are not implemented yet.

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
Planned comparison: one long allocation running the whole loop, versus chained jobs with
checkpoints between iterations.

TODO for mentee: implement both and write down when to prefer each.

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
TODO for mentee: add instructions for the testbed once Slurm scripts are implemented.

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
Unit tests are implemented in `tests/test_patterns/04-variational-loop/test_variational_loop.py`
covering checkpoint validation, stop-and-resume equivalence, fixed-seed convergence on Aer,
per-iteration seeding, and provenance recording.

TODO for mentee: add a `@pytest.mark.integration` test for the Slurm side once Slurm scripts are
implemented.
