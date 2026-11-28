# Pattern: Variational loop

Status: **planned, not implemented.** Nothing in this repo runs a variational loop yet. The
only related building block is `checkpoint.atomic_write_json` / `read_json`, which a loop can
use to save its state.

## Problem
An optimizer calls the quantum step many times, each call depending on the previous result.
The pattern should show how to run that on Slurm.

## Execution class
TODO for mentee: declare the class. A loop that needs a Runtime session is `simulator-only`
and must say so plainly; a loop that works without a session (for example each iteration as a
separate job) can be `hardware-eligible`. See
[docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
Planned comparison: one long allocation running the whole loop, versus chained jobs with
checkpoints between iterations.

TODO for mentee: implement both and write down when to prefer each.

## Quantum step
TODO for mentee: choose a small workload (for example a VQE-style ansatz on a simulator) and
the primitive used per iteration.

## Classical step
TODO for mentee: the optimizer, and where it runs.

## How to run
TODO for mentee: instructions for a simulator and for the testbed, once there is something to run.

## Tradeoffs
TODO for mentee: latency per iteration, queue behaviour between chained jobs, checkpoint
format and failure recovery, measured on the testbed.

## Expected output
TODO for mentee: describe the run directory and result once implemented.

## Testing
TODO for mentee: a unit test that resumes a loop from a checkpoint on a simulator, and a
`@pytest.mark.integration` test for the Slurm side.
