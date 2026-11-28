# Pattern: Decompose, route, reassemble

Status: **proposed, nothing implemented.** Design: [docs/pattern-06-design.md](../../docs/pattern-06-design.md).
Origin: the Proteasome Challenge 2026 (IBM Quantum and Cleveland Clinic Foundation, QDC26,
Apache-2.0; author Thaddeus Pellegrini), adapted by the mentor to run on a local kernel (a derivative work; see the design note). Repository:
https://github.com/qiskit-community/qdc-challenges-2026; attribution rules are in the design note.

## Problem
A problem too big to solve whole splits into pieces of very different cost. Solve each piece
with the cheapest method that is accurate enough, send only the hardest pieces to a QPU as one
multi-circuit job, and reassemble the answer.

## Execution class
`hardware-eligible`: the QPU step is a sampling job and needs no session. Simulator first. See
[docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
A prepare job, arrays for the classical pieces and for the post-processing, one task that
submits a single multi-circuit job and saves its id, a light retrieve job that reconnects to
that id, and a reassemble job. Dependencies use `afterok`, except where a Pattern 2 collect
stage must run after failures (`afterany`). Rationale: submit now, retrieve later, so no task
waits in a provider queue.

## Example workload
TODO: find a smaller molecule. The challenge's ixazomib (42 atoms) is too big for CI, laptops and
the Open Plan budget. See the design note.

## Quantum step
TODO for mentee: one `run()` with one circuit per hard piece (same shots for all), through
`ExecutorSampler` on the testbed, a simulator by default. Estimate the QPU time first.

## Classical step
TODO for mentee: per-piece solvers by size, the post-processing of sampled counts, and the
reassembly.

## How to run
TODO for mentee.

## Tradeoffs
- The QPU queue time is outside Slurm's control; the pattern avoids holding an allocation
  while waiting.
- One multi-circuit job means one queue wait, but one failure affects all its circuits.
- Open Plan budget (about 10 QPU minutes per 28 days per account) limits hardware runs to
  small examples.

## Expected output
TODO for mentee: a run directory as described in the design note, with `result.json`.

## Testing
TODO for mentee: unit tests on a simulator and an optional integration test.
