# Seed issues: starter tasks for mentees

Drafts, not real issues. Copy one into the "Mentee task" issue template to publish it.
Mentees have about 5 to 8 hours per week, so each task is sized to fit in one to two weeks.
Estimates are rough. Read [CONTRIBUTING.md](../CONTRIBUTING.md) first; every task must pass
`ruff check .` and `pytest`.

## Before publishing
- Create the label `mentee-task` (the template applies it) and milestones for the checkpoints:
  Checkpoint 1 (16 Dec 2026), Checkpoint 2 (18 Jan 2027), MVP (23 Feb 2027).
- The numbers below are the numbers in this file. The repository already uses #1 to #10, so on
  GitHub these issues get new numbers: write each prerequisite as a link to the real issue.
- Testbed work uses slurm-qiskit-cluster **v0.3.1**.

## Dependencies and suggested split

### Dependencies
Taken from the issue texts below:

```
1  needs nothing
2  needs nothing
3  needs 1; it also needs 2, unless it tests with hand-made counts
4  needs 2 and 3
5  needs nothing
6  needs a design note approved by the mentor before any code (the note itself can start at once)
7  needs nothing, but needs access to the Slurm testbed
8  needs nothing
```

Starting condition for each issue:

| Issue | Can start | Starts when |
|---|---|---|
| 1 | day one | no condition |
| 2 | day one | no condition |
| 3 | after 1 | issue 1 is merged; issue 2 is merged too, or the test uses hand-made counts |
| 4 | after 2 and 3 | issues 2 and 3 are merged |
| 5 | day one | no condition |
| 6 | day one (design note) | the note is written; the code waits for the mentor's approval |
| 7 | day one | testbed access is ready |
| 8 | day one | no condition |

Issues that can start on day one, in parallel: **1, 2, 5, 6 (design note only), 7, 8**.

### Suggested split for three mentees
This is a suggestion only. The mentor decides after seeing the mentees' backgrounds. The hours
below are the estimates from the issues; each mentee has about 5 to 8 hours a week, so the first
two weeks hold roughly 10 to 16 hours.

| Mentee | First | Then | Hours |
|---|---|---|---|
| A | issue 1 (Pattern 1 Hamiltonian and exact energy) | issue 3 (SQD post-processing) | about 14 |
| B | issue 2 (stand-in sampling circuit) | issue 6 (per-task provenance: design note first) | about 11 |
| C | issue 5 (Pattern 2 realistic workload) | issue 7 (testbed run) | about 11 |

Why this keeps everyone unblocked: A, B and C start on issues with no dependencies. Issue 3 needs
issue 1, which A has just finished, and can use hand-made counts if issue 2 is not merged yet. B
moves to issue 6 after writing the design note and waiting for approval, so B is never idle. C
needs testbed access (see below); if it is not ready, C starts with issue 5 and does issue 7
later.

Not placed in the first two weeks: issue 4 waits for issues 2 and 3, so it starts in week three
with whoever is free. Issue 8 (Pattern 4 design note) has no dependencies and is a good
filler for anyone who finishes early.

### Which issues need the Slurm testbed
- **Issue 7** needs the testbed: running the integration tests and the SIGTERM checks happens
  there. Arrange access for whoever takes it early.
- Issues 1 to 6 and 8 have no testbed step in their acceptance criteria; unit tests and local runs
  are enough.

## 1. Pattern 1: SIAM Hamiltonian and exact reference (about 6 h)

**Scope.** In a new module under `patterns/01-sample-then-postprocess/`, build the
6-orbital Single-Impurity Anderson Model Hamiltonian described in
[pattern-01-design.md](pattern-01-design.md) (12 qubits, FCI dimension 400) and an exact
ground-state energy for it. No sampling yet.
**Acceptance.**
- [ ] Function returning the Hamiltonian and the exact energy for a given number of orbitals.
- [ ] The 8-orbital instance reproduces the `-13.42249` reference energy of the testbed SIAM
      example (this checks the Hamiltonian convention).
- [ ] Unit test for both; runs without Slurm.

## 2. Pattern 1: stand-in sampling circuit with optional noise (about 6 h)

**Scope.** Implement the seeded, particle-number-conserving XX+YY brickwork circuit and a
sampler that runs it on Aer, with optional two-qubit depolarizing noise, returning counts.
Keep the sampling call behind one function, so a hardware sampler (`ExecutorSampler`, see
[pattern-01-design.md](pattern-01-design.md)) can replace Aer later.
**Acceptance.**
- [ ] Same seed gives the same counts.
- [ ] Noise off gives only bitstrings with the right particle number; noise on gives some
      that violate it (so configuration recovery has work to do).
- [ ] Unit test on a small system.

## 3. Pattern 1: SQD post-processing (about 8 h)

**Scope.** Given counts and the Hamiltonian from task 1, use `qiskit-addon-sqd` with its
default SCI solver to recover configurations and diagonalize in the subspace. Depends on
tasks 1 and 2 (or on hand-made counts for testing).
**Acceptance.**
- [ ] Returns energy estimate, subspace dimension and iteration count.
- [ ] Test asserts the estimate is not below the exact energy (variational bound), not tight
      accuracy.

## 4. Pattern 1: wire the SQD workload into the two-stage chain (about 6 h)

**Scope.** Following `examples/two_stage_chain/`, add `sample.py`, `postprocess.py`,
`.sbatch` files, `submit.sh` and `run_local.py` for the SQD workload, using
`RunDir.stage`, `provenance.record_stage` and the existing run-directory contract. Add
`HYBRID_BACKEND` selection (`aer` by default). On hardware the sample stage uses
`ExecutorSampler` (`qrmi.primitives.ibm`) with `default_shots` set explicitly. Depends on tasks 2
and 3. Hand-written `.sbatch` files only.
**Acceptance.**
- [ ] A local run produces `samples.json`, `result.json` and `provenance.json`.
- [ ] `submit.sh` test against a fake `sbatch`, like the two-stage example.
- [ ] Pattern 1 README: remove the TODOs that are now done.

## 5. Pattern 2: realistic fan-out workload and local driver (about 6 h)

**Scope.** In `examples/array_fan_out/` (or a new example), replace the GHZ task with a small
parameter sweep on a simulator, and add a `run_local.py` that runs all tasks and the collect
step without Slurm. Follow the two-level shape in [pattern-02-design.md](pattern-02-design.md):
`submit.sh` writes a `grid.json` (sweep points and chunk size), task `i` runs chunk `i` as one
multi-circuit job (or one parameter-array circuit), and collect merges the chunks and finds the
minimum. Confirm the workload and the mapping with the mentor first. A hardware path is
optional and must stay small (Open Plan budget).
**Acceptance.**
- [ ] `run_local.py --root DIR` produces `result.json` (landscape and minimum).
- [ ] The chunk size is a parameter; the number of tasks follows from the grid.
- [ ] A test covers one task failing: collect exits non-zero and the manifest shows the
      failing task id.
- [ ] Pattern 2 README updated.

## 6. Pattern 2: per-task provenance for job arrays (about 5 h)

**Scope.** `provenance.record_stage` rewrites one shared `provenance.json`, which is not safe
from parallel array tasks. Propose and implement a layout that is (for example per-task files
under `tasks/<stage>/` merged by `summarize`). Open a short design note first and wait for
mentor approval before coding.
**Acceptance.**
- [ ] Design note in `docs/` approved by the mentor.
- [ ] Parallel-task test (many subprocesses) shows no lost provenance entries.
- [ ] `docs/helpers.md` updated.

## 7. Run the job-array integration tests and the remaining SIGTERM checks on the testbed (about 5 h)

**Scope.** Set up the testbed (slurm-qiskit-cluster v0.3.1; [testing-on-the-testbed.md](testing-on-the-testbed.md)) and run
`PYTHONPATH=src pytest -m integration`, including `test_job_array_fan_out` and
`test_job_array_failed_tasks_are_recorded`, which have not been run yet. Fix whatever breaks in
the example or test. Also run the two SIGTERM checks still listed as unverified in
[testing-on-the-testbed.md](testing-on-the-testbed.md): the time-limit path, and that a stage
killed by a signal blocks an `afterok` dependent.
**Acceptance.**
- [ ] All integration tests pass on the testbed, or each failure is explained in an issue.
- [ ] Both SIGTERM checks are run and their results recorded in that file.
- [ ] `docs/testing-on-the-testbed.md` status note updated with the date and the result.
- [ ] No credentials in logs or commits.

## 8. Pattern 4: design note (about 5 h)

**Scope.** Write `docs/pattern-04-design.md` for the variational loop: one long allocation
versus chained jobs with checkpoints, the checkpoint format (using
`checkpoint.atomic_write_json`), failure and resume behavior, and the execution class
(declare plainly if it needs a session). Design only, no implementation.
**Acceptance.**
- [ ] Compares both Slurm mechanisms with trade-offs.
- [ ] Proposes a small simulator workload for the first implementation.
- [ ] Reviewed and approved by the mentor.
