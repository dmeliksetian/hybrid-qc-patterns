# Design: Pattern 4, Variational loop

Draft for mentor review. The scheduling trade-offs below are expectations to test during
implementation.

## Goal

A classical optimizer uses the result of each quantum evaluation to choose the parameters
for the next iteration. Slurm can give one job the entire loop or divide it among jobs
that run in sequence. Either way, iteration 11 needs the parameters produced by iteration 10.

**The first implementation uses only one long allocation and checkpoints after every iteration.**
For a small simulator workload, we expect the full loop to fit comfortably within one job. Keeping
the simulator and optimizer in memory avoids repeated startup and queue waits. Chained jobs are
compared here for a later follow-up, not included in the first workload.

## Trade-offs

| Aspect | One long allocation | Chained jobs |
|---|---|---|
| Queue time | The job queues once, but a long request may wait longer to start. | Shorter jobs may fit smaller scheduling gaps, but each block may queue again. |
| Startup and state | One Python process keeps the simulator and optimizer in memory. | Each job starts Python and restores the optimizer from a checkpoint. |
| Wall-time limit | The entire loop must fit in one allocation to finish without resubmission. | Only one block of iterations needs to fit in each allocation. |
| Resource use | The job holds resources throughout the loop, including remote evaluation waits. | Jobs release resources between blocks but still hold them while waiting for evaluations. |
| Failure recovery | Resume from the latest checkpoint in a new allocation. | A failure blocks `afterok` successors. Resume from the checkpoint and rebuild the remaining chain. |
| Early convergence | The process exits and releases the allocation immediately. | Cancel pending jobs or let them exit after reading the completion flag. |

## When to use each Slurm mechanism

Prefer **one long allocation** when the loop fits comfortably within the wall-time
limit, especially if iterations are short or rebuilding the optimizer is expensive.

Prefer **chained jobs** when the full loop risks timing out or the cluster can schedule
shorter requests more readily. Choose a block size that leaves time to save progress.

### Grouping iterations into jobs

For example, **100 iterations can run as 10 jobs of 10 iterations each**. Job 1 runs
iterations 1–10. Job 2 starts with `--dependency=afterok:<job_1_id>`, reads the checkpoint
and runs iterations 11–20. The same handoff continues through job 10. This reduces the
number of job starts from 100 to 10 while requiring only 10 iterations to fit in each
allocation. One iteration per job is useful when a single iteration already takes most
of the available wall time.

## First workload and execution class

Run the first implementation **only as one long allocation** using the same Estimator setup
as Pattern 2 (`patterns/02-batch-fan-out/work.py`): `qiskit_ibm_runtime.executor_estimator.Estimator`
with `AerSimulator.from_backend(FakeManilaV2(), seed_simulator=42)`, preset pass-manager
transpilation, `observable.apply_layout(qc.layout)`, and `default_shots=256`. Prepare
`Ry(theta)|0⟩` and minimize the expectation of `Z`. The ideal noiseless energy is
`cos(theta)`, with a minimum of −1 at π. Start at 1 radian and run 12 gradient descent
updates.

At each iteration, evaluate the current angle and the two shifts `theta ± π/2` in one
parameter-array Estimator call. The classical optimizer computes the gradient as half the
difference between the positive and negative shift energies, then subtracts 0.4 times the
gradient from the current angle. Because Pattern 2's Estimator is finite-shot and noisy,
`shots` and a base simulator `seed` are recorded in the checkpoint and each iteration sets
`options["simulator"]["seed_simulator"]` to `seed + completed_iterations` for reproducible,
per-iteration shot noise across uninterrupted and resumed runs, while plain gradient descent
still needs no momentum history to resume.

**Hardware-eligible. Neither schedule requires a Qiskit Runtime session.** The optimizer
supplies all parameters for each independent Estimator request. The first implementation
runs on a simulator. A future hardware run could use standalone jobs, each potentially
incurring a separate QPU queue wait. See [execution classes](execution-classes.md).

## Checkpoint and recovery

Initialize `checkpoint.json` in the shared run directory before submission. The initial
state for the simulator example is

```json
{
  "schema_version": 1,
  "run_id": "vqe-demo",
  "workload": "ry-z-v1",
  "shots": 256,
  "seed": 42,
  "max_iterations": 12,
  "step_size": 0.4,
  "completed_iterations": 0,
  "next_theta": 1.0,
  "last": null,
  "best": null,
  "converged": false
}
```

After each update, increment the completed count, store the next angle in radians, record
the most recently evaluated unshifted angle and its measured energy in `last`, and keep
the lowest energy seen at an unshifted angle with its corresponding angle in `best` (for
example, `{"theta": 1.0, "energy": 0.5239955010083164}` from a finite-shot estimate near
`cos(1.0)`). Recording `last` alongside `best` avoids relying solely on the minimum over
noisy evaluations, which can be biased low by shot noise. The fixed-length example leaves
`converged` false. An optimizer with an early stopping rule can set it when that rule is
satisfied.

Write each snapshot with `checkpoint.atomic_write_json(run.path / "checkpoint.json", state)`.
Atomic replacement lets readers see a complete snapshot. Only one job may write at a time.
The long allocation uses this file for recovery. Chained jobs also use it to pass state
between processes.

- **On startup**, load the snapshot with `checkpoint.read_json`. Check the run ID,
  schema, workload settings, iteration count and optimizer state. Fail on missing or
  invalid state. A chained job must start at its expected block boundary unless the
  run is already complete.
- **On failure**, exit nonzero so dependent jobs cannot proceed. If the job dies before
  checkpoint replacement, repeat the unfinished iteration. If it dies after replacement,
  the saved count already includes that update.
- **On resume**, confirm the old writer has stopped and cancel any pending successors.
  Read the saved count and submit one job or rebuild the chain for the remaining work.
  For example, after 14 committed updates the new first job starts at iteration 15.
- **On completion**, when the count reaches the limit or the optimizer has converged,
  atomically write the `best` and `last` pairs and completed count to `result.json`. If
  interrupted during this step, recreate the result from the checkpoint without another
  evaluation.
