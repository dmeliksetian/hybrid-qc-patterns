# Glossary

Short definitions of the terms the docs use. Each comes from this repository's own docs or from
the linked official documentation. Any entry that still says "definition to confirm" is not yet
checked by the maintainer.

## Slurm in 10 minutes

[Slurm](https://slurm.schedmd.com/) is the workload manager on HPC systems: you submit jobs, and
it decides when and where they run. These official pages cover what this project uses:

- [Quick Start User Guide](https://slurm.schedmd.com/quickstart.html): the basic ideas and commands.
- [`sbatch`](https://slurm.schedmd.com/sbatch.html): submit a job script. Options such as
  `--array`, `--dependency` and `--output` are described there.
- [Job arrays](https://slurm.schedmd.com/job_array.html): many similar jobs from one submission.
- [Job dependencies](https://slurm.schedmd.com/sbatch.html#OPT_dependency): `--dependency`
  (`afterok`, `afterany`, ...), which makes one job wait for another.
- [`squeue`](https://slurm.schedmd.com/squeue.html): see queued and running jobs.
- [`scancel`](https://slurm.schedmd.com/scancel.html): cancel a job.
- [`sacct`](https://slurm.schedmd.com/sacct.html): see finished jobs and their final state.

## Terms

**Aer** — Qiskit's local simulator (the `qiskit-aer` package). Used as the default backend in the
Pattern 1 design. See [pattern-01-design.md](pattern-01-design.md).

**afterany** — a Slurm dependency type: the job can start after the listed jobs have terminated,
whatever their outcome. Pattern 2's collect job uses it. See
[job dependencies](https://slurm.schedmd.com/sbatch.html#OPT_dependency).

**afterok** — a Slurm dependency type: the job can start only after the listed jobs have finished
successfully (exit code zero). If one fails, the dependent job does not run. Pattern 1 uses it. See
[job dependencies](https://slurm.schedmd.com/sbatch.html#OPT_dependency).

**array task** — one element of a Slurm job array. Each task gets its own index, available to the
script as `SLURM_ARRAY_TASK_ID`.

**atomic write** — writing a file so a reader never sees half of it. `atomic_write_json` writes a
temporary file in the same directory and then renames it over the target. See
[helpers.md](helpers.md).

**batch mode** — an IBM Quantum execution mode: a multi-job manager for workloads made of
independent jobs, submitted all at once. Open Plan users can use it. See
[IBM's execution modes](https://quantum.cloud.ibm.com/docs/en/guides/execution-modes).

**checkpoint** — saved state, written to disk, that lets a job be re-run or resumed. Here it means
`checkpoint.atomic_write_json` and `read_json` ([helpers.md](helpers.md)). Using checkpoints to
resume a long loop is planned for Pattern 4.

**collect stage** — in Pattern 2, the job that runs after the whole job array has ended. It checks
that every task finished and merges their results. See [pattern-02-design.md](pattern-02-design.md).

**Dice** — an external program for semistochastic heat-bath configuration interaction (SHCI)
calculations. In SQD chemistry workflows, IBM's
[`qiskit-addon-dice-solver`](https://qiskit.github.io/qiskit-addon-dice-solver) uses Dice to do
the Davidson diagonalization step, which lets SQD scale past 30 orbitals. That package does not
include a Dice executable; it provides a build script, so you build Dice yourself. Its supported
platforms are x86_64 Ubuntu 22.04 and 24.04. See also
[Dice's own documentation](https://sanshar.github.io/Dice/overview.html). In this repo, Dice is
optional and user-built: it is not vendored and not a dependency
([pattern-01-design.md](pattern-01-design.md)).

**execution class** — whether an example is *hardware-eligible* or *simulator-only*. See
[execution-classes.md](execution-classes.md).

**GHZ state** — an entangled state of n qubits that is an equal superposition of all-zeros and
all-ones. The examples sample a GHZ circuit because the ideal result is easy to check
(`ghz_weight` near 1.0).

**hardware-eligible** — an example that does not need a Runtime session, so it can run on a
simulator and then on real hardware, including Open Plan. See
[execution-classes.md](execution-classes.md).

**job** — one unit of work submitted to Slurm, usually with `sbatch`. It gets a job id.

**job mode** — an IBM Quantum execution mode: a single primitive request made without a context
manager. See [IBM's execution modes](https://quantum.cloud.ibm.com/docs/en/guides/execution-modes).

**manifest** — `manifest.json` in a run directory: the schema version, the run id and the status
of each stage (`pending`, `running`, `done`, `failed`). See [helpers.md](helpers.md).

**Open Plan** — one of IBM Quantum's access plans (see
[IBM's plans overview](https://quantum.cloud.ibm.com/docs/en/guides/plans-overview)). IBM's
documentation states that Open Plan users cannot submit session jobs, which is why this project
has a *simulator-only* class. See [execution-classes.md](execution-classes.md).

**provenance** — a record of what produced a result: package versions, backend, Slurm job ids,
timestamps. Serial stages write `provenance.json` with `provenance.record_stage`; parallel array
tasks write per-task files (`tasks/<stage>/<id>.provenance.json`) with
`provenance.record_task_provenance`, merged into `provenance[stage]["tasks"]` by
`RunDir.summarize`. See [helpers.md](helpers.md).

**QAMP** — the Qiskit Advocate Mentorship Program. This project is part of QAMP 2026.

**QPU** — a quantum processing unit: the quantum computer hardware that runs circuits.

**Qiskit Ecosystem** — the collection of tools made by researchers and developers who use Qiskit,
listed at the [Qiskit ecosystem page](https://www.ibm.com/quantum/ecosystem). Submitting this
project there is one of its deliverables.

**QRMI** — the Quantum Resource Management Interface: a vendor-agnostic library for HPC systems
to access, control and monitor quantum computational resources. See the
[QRMI repository](https://github.com/qiskit-community/qrmi). The testbed uses it.

**run directory** — the shared folder `<root>/<run_id>/` that chained jobs use to pass data to
each other: manifest, outputs, provenance and logs. See [helpers.md](helpers.md).

**Runtime session** — an IBM Quantum execution mode: a dedicated window for running a multi-job
workload, with exclusive access to the system during the window. Used for iterative or
variational algorithms. Open Plan users cannot submit session jobs. See
[IBM's execution modes](https://quantum.cloud.ibm.com/docs/en/guides/execution-modes).

**shared filesystem** — a directory visible from every compute node, so chained jobs on different
nodes can read each other's files. On the testbed it is `/shared`. See
[testing-on-the-testbed.md](testing-on-the-testbed.md).

**SIGTERM** — the signal Slurm sends to a job on `scancel` or when its time limit is reached.
`RunDir.stage` catches it and marks the stage `failed`. See [helpers.md](helpers.md).

**simulator-only** — an example that needs a Runtime session. It is developed and validated on a
simulator and is not run on Open Plan hardware. See [execution-classes.md](execution-classes.md).

**Slurm job array** — a way to submit many similar jobs at once with `sbatch --array`. Each task
runs the same script with a different index. See the
[official page](https://slurm.schedmd.com/job_array.html).

**SPANK plugin** — SPANK is the Slurm Plug-in Architecture for Node and job (K)control: a generic
interface for stackable plug-ins that can dynamically modify how jobs are launched. See the
[SPANK manual page](https://slurm.schedmd.com/spank.html). The testbed uses QRMI together with
SPANK plugins ([spank-plugins](https://github.com/qiskit-community/spank-plugins)).

**SQD** — Sample-based Quantum Diagonalization: classically post-processing noisy quantum samples
to get more accurate eigenvalue estimates. The Python package is
[`qiskit-addon-sqd`](https://github.com/Qiskit/qiskit-addon-sqd). In Pattern 1, the post-process
stage does configuration recovery and subspace diagonalization on the samples. See
[pattern-01-design.md](pattern-01-design.md).

**stage** — one step of a chain, such as `sample` or `postprocess`, tracked by name in the
manifest. In Pattern 2 the fan-out is also a stage, made of many array tasks. See
[helpers.md](helpers.md).

**testbed** — the [slurm-qiskit-cluster](https://github.com/dmeliksetian/slurm-qiskit-cluster)
Slurm cluster used to run the integration tests. See
[testing-on-the-testbed.md](testing-on-the-testbed.md).

**virtual environment** — an isolated Python installation for one project, made with
`python -m venv`. See the [`venv` documentation](https://docs.python.org/3/library/venv.html).

**WSL2** — Windows Subsystem for Linux 2, a way to run Linux tools on Windows. See
[Microsoft's install guide](https://learn.microsoft.com/windows/wsl/install).

## Tools

- [`ruff`](https://docs.astral.sh/ruff/): the linter the project uses (`ruff check .`).
- [`pytest`](https://docs.pytest.org/): the test runner.
