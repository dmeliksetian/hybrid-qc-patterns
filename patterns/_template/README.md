# Pattern: <name>

## Problem
What hybrid workload shape does this address? Who needs it?

## Execution class
`hardware-eligible` (no session; simulator first, then hardware) or `simulator-only`
(needs a session; if so, say why). See `docs/execution-classes.md`.

## Slurm mechanism
Dependency chain, job array, single allocation, ... and why.

## Quantum step
What runs on the QPU or simulator, and what crosses the host-QPU boundary.

## Classical step
Pre-/post-processing and where it runs (CPU, GPU).

## How to run
1. On a simulator (no Slurm needed):
2. On the Slurm testbed:

## Tradeoffs
Latency, queue behaviour, failure modes, checkpointing needs.

## Expected output
What a successful run produces and where.

## Testing
Unit test(s) and any `@pytest.mark.integration` test.
