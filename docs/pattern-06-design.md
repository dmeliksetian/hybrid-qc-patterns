# Design: Pattern 6, Decompose, route, reassemble

Status: **proposed, nothing implemented.** Stretch or showcase candidate; the MVP is patterns 1
and 2. Every item marked **Open** is undecided.

## Goal
Show the workflow shape "split one big problem into pieces, solve each piece with the cheapest
method that is accurate enough, send only the hard pieces to a QPU as one job, then reassemble
the pieces into one answer". It combines Pattern 1 (sample, then post-process) and Pattern 2
(fan-out), and adds two ideas of its own: **routing** work to different resources by size, and
**submit now, retrieve later** for the QPU job. Execution class: hardware-eligible (a
multi-circuit sampling job needs no session); see [execution-classes.md](execution-classes.md).

## Origin
The shape comes from the **Proteasome Challenge 2026**, an IBM Quantum challenge for the IBM
Quantum Developer Conference 2026 (QDC26, track A, `proteasome-inhibitor`), written by Thaddeus
Pellegrini. The source files in the challenge carry the header "(C) Copyright IBM and Cleveland
Clinic Foundation 2026" and the Apache-2.0 license notice, which requires keeping the notice
and marking changes. The challenge computes the electronic energy of ixazomib with an
embedded-wavefunction (EWF) workflow: Hartree-Fock, one cluster per atom, FCI, CCSD or
quantum-assisted SQD per cluster by size, and partitioned-cumulant energy reconstruction. It runs
on IBM Quantum Serverless.

The local notebook behind this pattern is an adaptation by the project mentor that runs on a
local kernel instead of Serverless, written using the challenge package. Treat it as a
**derivative work** of the challenge: a check of 29 of the challenge's Python files found that
the notebook's own functions are not copies, but two of its helpers follow the challenge's code
step for step (the cluster mean-field object built from the cluster's own integrals, and the LUCJ
circuit construction). The partitioned-cumulant energy code was not found in the files checked.
The pattern is not tied to chemistry; the example workload is.

Facts checked against the challenge repository (`qdc-challenges-2026`):
- The repository root `LICENSE` is Apache-2.0, matching the file headers.
- The contest rules forbid sharing solutions during the conference (rule 6); it ended on 13
  November 2026, and the rules then allow discussing approaches and solutions freely.
- The ixazomib geometry in the local notebook (`molecule_ixazomib.xyz`) is the challenge's
  `serverless_bundle/configs/system_ixazomib.xyz` with a comment line added. Treat it as
  challenge data: keep the attribution.
- The challenge vendors **Vayesta** (Apache-2.0, unmodified, upstream commit `e9e48c7`) and
  **qiskit-addon-sqd** (Apache-2.0). Both are compatible with this repo's license, so an
  optional extra is possible.
- The challenge's QRMI backend (`quantum_fragment_methods/qpu/qrmi.py`) still uses the old IBM
  resource names (`qiskit-runtime-service`, `QRMI_IBM_QRS_*`), which stopped working on
  2026-11-21. Do not copy it; use the new names (see
  [testing-on-the-testbed.md](testing-on-the-testbed.md)).

Attribution rules for this repo:
- Credit the challenge, IBM Quantum, the Cleveland Clinic Foundation and the author in the
  pattern README and any example.
- If any code, text or data is copied or adapted, keep its license and copyright notice, mark the
  changes, and add a `NOTICE` entry (the geometry file already counts).
- Cite Nusspickel and Booth, PRX 12, 011046 (2022) for the energy functional.
- Because the notebook is a derivative, any example built from it carries the Apache-2.0 license
  text, the IBM and Cleveland Clinic Foundation notice where their code or data is used, and a
  statement of the changes (local kernel instead of Serverless).
- Challenge repository: https://github.com/qiskit-community/qdc-challenges-2026

## Workflow

```
 prepare ──afterok──▶ solve classical pieces (array, one task per piece, by size)
    │                        │
    └──afterok──▶ sample hard pieces: ONE multi-circuit QPU job, job id saved
                             │
        retrieve (polls job id) ─afterok─▶ post-process hard pieces (array)
                                                   │
                       reassemble (all pieces) ◀───┘
```

1. **prepare** (one job): run the global step (for example a mean-field calculation) and split
   the problem into pieces. Write one input file per piece and a catalog with each piece's size.
2. **route**: a rule on the piece size picks the solver: small pieces exact, medium pieces
   approximate classical, the largest pieces quantum-assisted. The thresholds are parameters
   in the run directory, not constants in code.
3. **classical pieces** (array): task `i` solves piece `i`. Memory per task follows the piece
   size, so the array may be split into several arrays with different resource requests.
4. **quantum sampling** (one task): build and transpile the circuits of all hard pieces and
   submit them as **one job**, with one circuit per piece in one `run()` call. Save the job id
   in the run directory straight after submission, then exit. This task does not wait in the
   QPU queue (see "Submit now, retrieve later").
5. **retrieve** (light job): read the saved job id, wait for the job or poll it, and write the
   sampled counts per piece.
6. **post-process hard pieces** (array): task `i` turns piece `i`'s counts into a result.
7. **reassemble** (one job): check that every piece is `done`, then combine the piece results
   into the final answer. It uses `RunDir.summarize`, as in Pattern 2.

## Submit now, retrieve later
A task that blocks on a provider queue holds its Slurm allocation and can hit the partition
time limit (30 minutes on the `quantum` partition of the testbed). So the submitting task
records the job id and ends, and a separate retrieve stage reconnects to it. Rules:
- Write the job id and the ids of the pieces it covers to the run directory atomically,
  immediately after submission.
- Reconnect, never resubmit: if the record exists, retrieval uses it, and a second submit is a
  no-op unless a person deletes the record.
- Clear the record only after the results are safely stored, never on an interrupt or error:
  the job may still be running remotely.
- Estimate the QPU time before submitting (circuit depth, two-qubit gate count, shots) and make
  submission a deliberate step.

## Run directory contract
```
<root>/<run_id>/
  manifest.json              schema version, run_id, stage statuses
  catalog.json               pieces: id, size, chosen solver
  pieces/<i>.h5              per-piece inputs written by prepare (format decided by the workload)
  tasks/<stage>/<i>.json     per-task status, written only by task i (as in Pattern 2)
  out/<i>.json               per-piece result
  qpu_job.json               job id, piece ids, source of the inputs (see "Submit now")
  samples/<i>.json           sampled counts per piece, written by retrieve
  result.json                reassembled answer
  logs/
```

## Library surface (`hybrid_patterns`)
- Existing: `RunDir.create`, `RunDir.stage`, `RunDir.summarize`, `checkpoint.atomic_write_json` and
  `read_json`, `provenance`.
- **Open: a QPU-job record helper** (`save`, `load`, `clear` for `qpu_job.json`), written once for
  patterns 3 and 5, with the rules above.
- **Open: provenance.** Same per-task layout question as Pattern 2.
- **Open: retries** around submission and retrieval.

## Backend selection
`HYBRID_BACKEND`, local simulator by default, credentials from the environment only. On the
testbed, hardware runs go through QRMI and `ExecutorSampler` (`qrmi.primitives.ibm`), with
`default_shots` set explicitly. One `run()` carries many circuits, but all circuits in one
`run()` must use the same number of shots.

## Example workload
**Open: find a smaller molecule.** The ixazomib workload from the challenge is too big for this
repo's examples; the pattern needs a smaller molecule (or another decomposable problem) chosen
and checked first.

**Open.** The challenge workload (ixazomib, 42 fragments, 100,000 shots per circuit,
fragments of 20 or more orbitals) is far too large for CI, for mentees' laptops and for the
Open Plan budget of about 10 QPU minutes per 28 days per account. A teaching example needs:
- a small molecule (or a toy decomposable problem) where **every** piece, including the
  quantum-assisted ones, can be run on a simulator, so CI and mentees need no QPU. The pieces do
  not have to be solvable by exact classical methods; they only have to be small enough to
  simulate;
- a local sampling path that exercises the real data flow (for example a symmetry-aware
  simulator, as the notebook does for its local runs);
- a hardware path limited to a few small circuits and few shots, behind an explicit estimate.
**Open:** dependencies. The notebook needs Vayesta (pinned git commit), PySCF, ffsim and
qiskit-addon-sqd. Vayesta and qiskit-addon-sqd are Apache-2.0, so an optional extra is
possible. Vayesta has no PyPI release and builds from source (C compiler, CMake, BLAS), which is
heavy for CI; decide whether CI installs it or the example runs from a prepared dump.

## Failure handling
| Failure | Behaviour |
|---|---|
| a classical piece fails | its task file says `failed`; reassemble marks the stage failed and lists the ids |
| submission fails | no `qpu_job.json` is written; rerun the sampling task |
| the QPU job fails or is cancelled | retrieve reports it and keeps `qpu_job.json`; a person decides whether to delete it and resubmit |
| retrieve is interrupted | rerun it; it reconnects to the saved job |
| one piece needs a re-run | rerun its task only, then rerun reassemble |

## Testing
- Unit (CI, simulator only): routing by size; the job record rules (write, reconnect, no
  duplicate submit, clear only after results); reassembly from pieces; a missing piece makes
  reassemble fail.
- Integration (`@pytest.mark.integration`): the full chain on the testbed with simulator
  backends. A small hardware run is optional and never required to pass.

## Out of scope
Large production molecules, error mitigation (Pattern 5), sessions, and any claim about
accuracy or speed on hardware.
