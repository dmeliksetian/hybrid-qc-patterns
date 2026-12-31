# Design proposal: Pattern 1, Sample then post-process

Status: **implemented** in [patterns/01-sample-then-postprocess](../patterns/01-sample-then-postprocess/README.md).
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

```text
sample
  --afterok--> prepare-1 (normal partition)
  --afterok--> iter-1-batch (array 0..B-1)
  --afterany--> iter-1-reduce (+ prepare-2)
  --afterok:iter-1-reduce--> iter-2-batch (array 0..B-1)
  --afterany:iter-2-batch,afterok:iter-1-reduce--> iter-2-reduce (+ prepare-3)
  ...
  --afterok:iter-(N-1)-reduce--> iter-N-batch (array 0..B-1)
  --afterany:iter-N-batch,afterok:iter-(N-1)-reduce--> iter-N-reduce --> result.json
```

### Run directory additions
```text
runs/<run_id>/
  sqd_config.json                      persisted SQD settings (num_iterations, num_batches, samples_per_batch, max_davidson_cycles, sqd_seed)
  batches/<iter>/<b>.npz               pre-subsampled batch inputs for iteration <iter>, batch <b>
  out/<iter>/<b>.json                  batch result (energy, subspace_dim, occupancies)
  state/iter-<k>-reduce.json           best energy so far, corresponding subspace_dim, and occupancies for next iteration
  tasks/<stage>/<id>.provenance.json   per-task provenance from provenance.record_task_provenance
```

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
    - Recovers configurations from `samples.json` using the prior iteration's `occupancies`
     (uniform on iteration 1), post-selects, and recreates the RNG from `sqd_seed`
     (defaulting to the run's seed when not separately configured): iteration `1` skips
     no draws and uses the first draw for `subsample_batch`; iteration `k >= 2` skips
     `2k - 3` draws, then uses one draw for `recover_configurations` and one draw for
     `subsample_batch` to match single-job `run_sqd_postprocess` parity.
    - Atomically writes each batch input to `batches/<iter>/<b>.npz`.
2. **Batch task**(`iter-<k>-batch`, array task `b` for `0..num_batches-1`):
    - Reads `batches/<iter>/<b>.npz`, runs SCI diagonalization, and atomically writes
     `out/<iter>/<b>.json` (`energy`, `subspace_dim`, `occupancies`).
    - Writes per-task provenance via `provenance.record_task_provenance`.
3. **Reduce step** (`iter-<k>-reduce`):
    - Runs even if a batch task fails (`afterany`), and calls `run.summarize("iter-<k>-batch", ...)`
     first, before reading `out/<iter>/<b>.json` or writing any state or `result.json`, 
     so a failed batch or summary check does not leave a partial `result.json` or trigger
     downstream work.
    - Checks every `out/<iter>/<b>.json` for existence and validity; if any batch is 
     missing or failed, records the failure in `manifest.json` and exits non-zero 
     without writing `result.json` or starting the next iteration's batches.
    - Compares candidate batch energies against the running best (`best_energy`, 
     `best_subspace_dim` carried from `state/iter-<k-1>-reduce.json`) and persists 
     `best_energy`, `best_subspace_dim`, and `occupancies` separately in `state/iter-<k>-reduce.json`.
    - Run prepare for `<k+1>` when more iterations remain, and updates `manifest.json`
     for the reduce stage via `run.summarize(...)`.
    - On the final iteration, writes `result.json` in the existing single-job schema
     using the tracked best `energy` and `subspace_dim`.

### Settings and submission
- Extra CLI arguments passed to `submit.sh` are forwarded to sample.py (so `--seed`
remains the sampling seed). `submit.sh` reads `HYBRID_SQD_NUM_BATCHES` and
`HYBRID_SQD_NUM_ITERATIONS` (with optional `--num-batches` / `--num-iterations` flags
stripped before forwarding) to size the job arrays and dependency chain.
- `sqd_config.json` intentionally omits `num_orbitals` and `nelec` (which already live in
`samples.json` and are unknown to `submit.sh`). It stores the SQD-specific controls:
`num_iterations`, `num_batches`, `samples_per_batch`, `max_davidson_cycles`, and
`sqd_seed` (populated from `HYBRID_SQD_*` env vars or matching CLI/config defaults,
falling back to the run's `seed` for `sqd_seed`).
- Dependency wiring:
  - `sample --afterok--> prepare-1 --afterok--> iter-1-batch`
  - `iter-1-batch --afterany--> iter-1-reduce`
  -  For `k >= 2`: `reduce <k-1>` runs prepare for `k` at its end, `iter-<k>-batch` uses
`--dependency=afterok:<iter-(k-1)-reduce> --kill-on-invalid-dep=yes`, and
`iter-<k>-reduce` uses `--dependency=afterany:<iter-k-batch>,afterok:<iter-(k-1)-reduce> --kill-on-invalid-dep=yes`.
- Local execution (no Slurm) runs the same prepare, batch, and reduce functions in-process so
the fan-out path matches single-job `result.json` on energy and `subspace_dim` for
identical inputs.

## Out of scope
Second post-processing workload (open question), mitigation wrapper, session-based (simulator-only)
variants, multi-QPU, Qiskit Ecosystem submission.
