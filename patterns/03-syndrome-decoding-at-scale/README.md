# Pattern: Sample syndromes, decode at scale

Status: **proposed, nothing implemented.** Design: [docs/pattern-03-design.md](../../docs/pattern-03-design.md).

## Problem
Quantum error correction experiments produce huge numbers of syndrome shots that a classical
decoder must process. Decoding many shots is independent work, so it parallelizes across a Slurm
array. This pattern shows how to chunk the shots, decode in parallel, and merge logical error
rates. Offline decoding only; no real-time claims.

## Execution class
`simulator-only` for the sampling step until dynamic-circuit repetition codes are verified to
run without a session; a hardware source is optional. See
[docs/execution-classes.md](../../docs/execution-classes.md).

## Slurm mechanism
A generate job writes chunked syndromes, a job array decodes one chunk per task, and a collect
job (`--dependency=afterany`) checks every chunk and merges the counts. The same mechanics as
Pattern 2.

## Quantum step
TODO for mentee: a syndrome source for a repetition code, a simulator by default.

## Classical step
TODO for mentee: the decoder, the merge into logical error rates with uncertainties.

## How to run
TODO for mentee.

## Tradeoffs
TODO for mentee: chunk size against file count and memory; decode speedup with the number of
tasks; what the example does not show (real-time decoding).

## Expected output
TODO for mentee: a run directory as in the design note, with `result.json`.

## Testing
TODO for mentee: unit tests on a simulator and an optional integration test.
