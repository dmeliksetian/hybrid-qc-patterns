# Seed issues: starter tasks for mentees

Drafts, not real issues. Copy one into the "Mentee task" issue template to publish it.
Mentees have about 5 to 8 hours per week, so each task is sized to fit in one to two weeks.
Estimates are rough. Read [CONTRIBUTING.md](../CONTRIBUTING.md) first; every task must pass
`ruff check .` and `pytest`.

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
`HYBRID_BACKEND` selection (`aer` by default). Depends on tasks 2 and 3. Hand-written
`.sbatch` files only.
**Acceptance.**
- [ ] A local run produces `samples.json`, `result.json` and `provenance.json`.
- [ ] `submit.sh` test against a fake `sbatch`, like the two-stage example.
- [ ] Pattern 1 README: remove the TODOs that are now done.

## 5. Pattern 2: realistic fan-out workload and local driver (about 6 h)

**Scope.** In `examples/array_fan_out/` (or a new example), replace the GHZ task with a small
parameter sweep over circuits on a simulator, and add a `run_local.py` that runs all tasks and
the collect step without Slurm.
**Acceptance.**
- [ ] `run_local.py --root DIR` produces `result.json`.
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

**Scope.** Set up the testbed ([testing-on-the-testbed.md](testing-on-the-testbed.md)) and run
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

## 8. Pattern 3: design note (about 5 h)

**Scope.** Write `docs/pattern-03-design.md` for the variational loop: one long allocation
versus chained jobs with checkpoints, the checkpoint format (using
`checkpoint.atomic_write_json`), failure and resume behavior, and the execution class
(declare plainly if it needs a session). Design only, no implementation.
**Acceptance.**
- [ ] Compares both Slurm mechanisms with trade-offs.
- [ ] Proposes a small simulator workload for the first implementation.
- [ ] Reviewed and approved by the mentor.
