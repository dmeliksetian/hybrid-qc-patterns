# Design proposal: Pattern 1, Sample then post-process

Status: **approved spec, for the mentees to implement.** Not implemented in this repo.
Decisions below are resolved by the mentor. Library helpers listed under "Library surface"
already exist in `src/hybrid_patterns/`.

## Goal
Show the canonical "QPU produces samples, a large classical job consumes them" shape as
two (optionally three) chained Slurm jobs, runnable end to end on a simulator with no
Slurm, and on the testbed with real Slurm dependencies. Execution class: hardware-eligible (no
Runtime session, so it can run on Open Plan hardware in job or batch mode); see `docs/execution-classes.md`.

## Workflow

```
 sbatch sample.sh ──afterok──▶ sbatch postprocess.sh
   (1 CPU, QPU call)            (many CPUs / memory, no QPU)
   writes samples/              reads samples/, writes result/
```

1. **sample** job: build circuit, transpile, submit via `ExecutorSampler` from `qrmi.primitives.ibm` (on the
   testbed, via the QRMI-backed resource `ibm-quantum-compute-service`; `SamplerV2` is deprecated since qrmi 0.27.0 and its default shots differ, so set `default_shots` explicitly), write raw
   bitstring counts plus provenance to a run directory.
2. **postprocess** job: starts only if sample succeeded
   (`--dependency=afterok:<id> --kill-on-invalid-dep=yes`), reads the run directory,
   runs SQD-style configuration recovery and subspace diagonalization, writes results.
3. Optional **report** job (`afterany`) to collect logs; probably skip in MVP.

The only coupling between stages is a **run directory on a shared filesystem**. No
state lives in Slurm or in memory, so each stage is re-runnable on its own.

## Run directory contract
```
runs/<run_id>/
  manifest.json      schema version, run_id, stage statuses
  samples.json       bitstring -> count (plus num_qubits, shots)
  provenance.json    backend/resource name, qiskit + library versions, QPU job id,
                     slurm job ids, timestamps, git commit
  result.json        postprocess output (energy estimate, subspace dim, iterations)
```
Writes are atomic (temp file then rename), so a half-written file is never read as input.
The run directory is passed to the jobs as an exported `RUN_DIR` environment variable, so the postprocess job knows where to look.

## Library surface (`hybrid_patterns`), only what this pattern needs
- `provenance.collect(...)` / `provenance.record_stage(path, stage, **extra)`: versions,
  backend, job ids. `collect` returns the record; `record_stage` calls it and stores the
  result under the `stage` key of `provenance.json`, so each stage owns its own entry.
- `checkpoint.atomic_write_json` / `read_json` (loop-state checkpointing is for pattern 4).
- No Slurm helper: hand-written `.sbatch` files and a short `submit.sh` that chains them
  with `sbatch --parsable --dependency=afterok`.
- `retry.with_backoff(fn, ...)` around the QPU submit, bounded attempts, only for
  transient errors.

## Backend selection
One env var (e.g. `HYBRID_BACKEND`): `aer` (default, local simulator) or
`ibm-quantum-compute-service`. Pattern code never mentions the old
`qiskit-runtime-service` / `QRMI_IBM_QRS_*` names. Credentials come from the environment
only; nothing in the repo.

## Example workload (SQD-style)
A 6-orbital Single-Impurity Anderson Model (12 qubits, FCI dimension 400), sampled with
a stand-in circuit such as a seeded, particle-number-conserving XX+YY brickwork (not LUCJ), with
optional 2q depolarizing noise on Aer so configuration recovery has work to do.
A good test of the Hamiltonian convention: the 8-orbital instance should reproduce the
-13.42249 reference energy of the testbed SIAM example. SQD accuracy depends on how well
the samples cover the space, so tests should assert the variational bound, not tight error.

## Failure handling
| Failure | Behaviour |
|---|---|
| sample job fails | postprocess never starts (`afterok` + `kill-on-invalid-dep`), run dir keeps `manifest.json` status `failed` |
| transient QPU error | bounded retry inside sample job; no blind resubmission of paid work |
| postprocess fails/times out | samples are kept; re-submit postprocess alone with the same `run_id` |
| duplicate submit | sample stage refuses to overwrite an existing `samples.json` unless `--force` |

## Testing
- Unit (CI, simulator only): atomic writes, provenance
  fields, retry logic with a fake that fails N times, full sample+postprocess in-process
  on a tiny system via Aer.
- Integration (`@pytest.mark.integration`, testbed only): submit the real chain with
  `sbatch`, poll `sacct`, assert dependency ordering and the run directory contents.

## Decisions (resolved)
1. Solver: `qiskit-addon-sqd` with its default SCI solver. Dice is an optional,
   user-built external tool: not vendored, not a dependency. (`qiskit-addon-sqd` declares
   Apache-2.0, `requires-python >=3.10` with 3.13 classified, so Python 3.13 works and no
   fallback to 3.12 was needed. Nothing is claimed here about Dice's license.)
2. Two jobs (sample, postprocess).
3. Shared path: `cluster/docker-compose.yml.template` in slurm-qiskit-cluster v0.3.1
   defines a `shared` volume, a bind mount of the host `../shared` directory, mounted at
   **`/shared`** in slurmctld, c1, c2, q1, g1, qg1 and login. The testbed's quantum
   Python packages live in `/shared/pyenv`, and its host `shared/data/` is available as
   `/shared/data`. The run directory therefore goes under `/shared/data/hybrid-runs`.
   Do not confuse it with `/data`, a *different* named volume (`slurm_jobdir`).
   Partitions (slurm.conf.template): `normal` (c1, c2), `quantum` (q1, 30 min cap).
4. Layout as proposed.

## Optional SQD fan-out (`--fanout`)
When `--fanout` is passed to `submit.sh` (the single-job `postprocess` path remains the
default), SQD diagonalizations scale out across Slurm job arrays while preserving
iteration-to-iteration occupancy coupling:

sample ─afterok─▶ prepare 1 ─afterok─▶ [iter 1: array 0..B-1] ─afterok─▶ reduce 1 (+ prepare 2) ─afterok─▶ [iter 2: array 0..B-1] ─afterok─▶ reduce 2 … ─▶ result.json

### Run directory additions
runs/<run_id>/
batches//.npz          pre-subsampled batch inputs for iteration , batch 
out//.json             batch result (energy, subspace_dim, occupancies)
tasks//.provenance.json   per-task provenance from provenance.record_task_provenance

### Stages and manifest keys
In fan-out mode, per-iteration stage keys (`iter-1-prepare`, `iter-1-batch`, `iter-1-reduce`,
`iter-2-batch`, `iter-2-reduce`, …) replace `postprocess` in `manifest.json`; `submit.sh --fanout`
creates all of them with status `pending` when initializing the run directory. The default
single-job path keeps `postprocess`.
1. **Prepare step**(shared helper function):
    - Iteration 1 runs as its own small Slurm job on the `normal` partition after `sample`
     (so hardware runs do not hold QPU resources for classical work and batches can be
     regenerated without re-sampling).
    - Iterations `k >= 2` run the same prepare function at the end of `reduce <k-1>`.
    - Recovers configurations from `samples.json` using the prior iteration's best occupancies
     (uniform on iteration 1), post-selects, subsamples `num_batches` deterministically with
     the run `seed` (plus iteration/batch index), and atomically writes `batches/<iter>/<b>.npz`.
2. **Batch task**(`iter-<k>-batch`, array task `b` for `0..num_batches-1`):
    - Reads `batches/<iter>/<b>.npz`, runs SCI diagonalization, and atomically writes
     `out/<iter>/<b>.json` (`energy`, `subspace_dim`, `occupancies`).
    - Writes per-task provenance via `provenance.record_task_provenance`.
3. **Reduce step** (`iter-<k>-reduce`):
    - Verifies every `out/<iter>/<b>.json` exists and is valid; if any batch is missing or
     failed, fails clearly without writing a partial `result.json` or next-iteration batches.
    - Selects the lowest-energy batch, records occupancies for iteration `<k+1>`, runs
     prepare for `<k+1>` when more iterations remain, and updates `manifest.json` via
     `run.summarize(...)`.
    - On the final iteration, writes `result.json` in the existing single-job schema.

### Submission and local execution
- `submit.sh --fanout` chains stages with `--dependency=afterok:<id> --kill-on-invalid-dep=yes`.
- Local execution (no Slurm) runs the same prepare, batch, and reduce functions in-process so
  the fan-out path matches single-job `result.json` on `energy` and `subspace_dim` for identical inputs.

## Out of scope
Second post-processing workload (open question), mitigation wrapper, session-based (simulator-only)
variants, multi-QPU, Qiskit Ecosystem submission.
