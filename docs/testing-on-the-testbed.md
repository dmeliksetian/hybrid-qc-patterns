# Testing on the testbed

Integration tests (`@pytest.mark.integration`) run on
[slurm-qiskit-cluster](https://github.com/dmeliksetian/slurm-qiskit-cluster) **v0.3.0**.
This page only lists what matters for this repo; the cluster's own docs cover the rest:

- [InstallationGuide.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.0/InstallationGuide.md):
  install, start (`./setup/04-start-cluster.sh`), verify (`./setup/05-verify.sh`), updating
  packages, troubleshooting
- [CHEATSHEET.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.0/CHEATSHEET.md):
  common tasks, updating credentials
- [UPGRADING.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.0/UPGRADING.md):
  the QRMI rename (below)

> Status: the steps below were run on v0.3.0 (2026-11-06) with `tests/test_slurm_chain_integration.py`,
> which runs `examples/two_stage_chain/submit.sh` for real (simulator only, no QPU): 2 passed
> in about 9 s. The QPU path has **not** been tested.

## Important points

1. **Use v0.3.0 or later.** It uses the new IBM names `ibm-quantum-compute-service` and
   `QRMI_IBM_QCS_*`. The old `qiskit-runtime-service` / `QRMI_IBM_QRS_*` names stop working on
   2026-11-21, so never use them in code, scripts or config here.
2. **Check the cluster first.** `./setup/05-verify.sh` must pass before you blame this repo.
   Add `--qrmi` only if you have credentials and QPU time (it submits a real quantum job).
3. **`/shared` is the host's `./shared/` directory**, mounted on every node including
   `login`. Anything the jobs need (this repo, run directories) must live under it.
   `/data` is a different volume.
4. **Packages come from `/shared/pyenv`**, not from the images. Add what this repo needs
   (e.g. `pytest`, `qiskit-addon-sqd`) with the cluster's `utilities/install-packages.sh`
   (see "Updating packages" in the installation guide). Do not rebuild images for this.
5. **This repo is not pip-installed on the cluster.** Put a checkout under `shared/data/`
   on the host (that path is gitignored by the testbed repo, unlike other `shared/`
   subdirectories) and set `PYTHONPATH=/shared/data/<checkout>/src`. Job scripts must do
   the same in their `setup` lines. Uncommitted work can be copied with `rsync -a
   --exclude .git --exclude __pycache__ ./ <testbed>/shared/data/<checkout>/`.
6. **No QPU needed for most tests.** Run the Slurm chain with a simulator backend on the
   `normal` partition. Real hardware needs the `quantum` partition (`--gres=qpu:1
   --qpu=<name>`, 30-minute cap) and an IBM account configured in the cluster.
7. **Credentials stay out of this repo.** They go in the cluster's `qrmi_config.json`
   (gitignored there; see "Configure credentials" in the installation guide). Open Plan
   accounts cannot submit session jobs, so only hardware-eligible (non-session) examples run
   on hardware; simulator-only examples stay on simulators. The testbed config uses QRMI
   `batch` mode, which the maintainer has tested on an Open Plan account both inside the
   cluster and outside it (see `docs/execution-classes.md`).

## Running the integration tests

From the host, open a shell on the login node (its container is named `login`):

```bash
podman exec -it login bash
source /shared/pyenv/bin/activate
cd /shared/data/<checkout>
PYTHONPATH=src pytest -m integration
```

`pyproject.toml` deselects integration tests by default, and the `-m` on the command line
overrides that (verified: `14 deselected, 2 selected`). CI never runs them. The container
user is `root`; Python is 3.12 in `/shared/pyenv`.

## Troubleshooting

- **Never pass `sbatch --export=ALL,VAR=value`** (or any `--export`). On this testbed it
  makes slurmd fetch the user environment and die with `fatal: clone: Operation not
  permitted`; the node's container restarts, the job hangs in `R` with no log file, and
  the node shows `NOT_RESPONDING`. `export VAR` in the submitting shell instead; sbatch
  passes the environment on by default.
- **Node stuck `NOT_RESPONDING` after a container restart** (`slurmctld.log` shows `No
  route to host`): the controller kept the node's old IP. Run `scontrol reconfigure` from
  the login node, then `scancel` the stuck jobs.
- Check that the cluster itself is fine with a trivial job before blaming the repo:
  `sbatch --wait -w c1 --wrap hostname`.
- `podman`, not `docker`: `podman ps`, `podman exec -it login bash`.

## Writing an integration test

- Submit through the same `submit.sh` the example uses, with run
  directories under `/shared/data/...`.
- Assert on outcomes, not on timing: final `manifest.json` stage statuses, output files,
  and job ordering from `sacct -j <ids> --format=JobID,State,Start,End` (accounting is
  provided by `slurmdbd`). Poll with a timeout; never `sleep` a fixed time.
- Test the failure path too: make the first stage fail and assert the second ends
  `CANCELLED` and never started.
- Clean up or give each run a unique id; the helpers refuse to reuse a run directory.
- **Job ids repeat.** After the cluster is recreated, job ids restart at 1 but `slurmdbd`
  keeps the old rows, so `sacct -j <id>` can return a previous run's records and make a
  test pass or fail for the wrong reason. Always pass `-S <time just before submit>`. Do
  not delete the run directory until the jobs have really finished.

When something misbehaves, look in `<run dir>/logs/` first, then `squeue`, then the
cluster's troubleshooting section.
