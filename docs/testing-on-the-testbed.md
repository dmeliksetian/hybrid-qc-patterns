# Testing on the testbed

Integration tests (`@pytest.mark.integration`) run on
[slurm-qiskit-cluster](https://github.com/dmeliksetian/slurm-qiskit-cluster) **v0.3.1**.
This page only lists what matters for this repo; the cluster's own docs cover the rest:

- [InstallationGuide.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.1/InstallationGuide.md):
  install, start (`./setup/04-start-cluster.sh`), verify (`./setup/05-verify.sh`), updating
  packages, troubleshooting
- [CHEATSHEET.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.1/CHEATSHEET.md):
  common tasks, updating credentials
- [UPGRADING.md](https://github.com/dmeliksetian/slurm-qiskit-cluster/blob/v0.3.1/UPGRADING.md):
  the QRMI rename (below)

> Status: the integration tests were last run on 2026-11-29 (commit `962dd0c`) on a cluster with
> v0.3.x node images and a shared environment with Python 3.12.15 and Qiskit 2.6.2. v0.4.0, which
> moves to Python 3.13, has **not** been tested. `tests/test_slurm_chain_integration.py` runs
> `examples/two_stage_chain/submit.sh` and `examples/array_fan_out/submit.sh` for real, including
> their failure paths (simulator only, no QPU): 4 passed in about 24 s. The manual SIGTERM check
> below was not rerun; its result is dated separately. The QPU path has **not** been tested.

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
   the same in their `setup` lines. Uncommitted work can be copied from the repo root with:

   ```bash
   rsync -a --exclude .git --exclude private --exclude __pycache__ --exclude .pytest_cache \
     --exclude .ruff_cache --exclude '*.egg-info' ./ <testbed>/shared/data/<checkout>/
   ```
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
overrides that (verified: `61 deselected, 4 selected`). CI never runs them. The container
user is `root`; Python is 3.12 in `/shared/pyenv`.

## Checking that SIGTERM reaches a stage under sbatch

`RunDir.stage(...)` marks a stage `failed` when it receives SIGTERM (Slurm sends it on
`scancel` and on a time limit). The unit test signals a Python subprocess directly; this
manual check confirms the signal also reaches Python when bash starts it under `sbatch`.

On the login node, with `PYTHONPATH` pointing at your checkout's `src`. Use the real directory
name, not a placeholder: a literal `<name>` in an `.sbatch` file is parsed by bash as a
redirection and the job fails before Python starts.

`stage.py`:

```python
import sys, time
from hybrid_patterns.rundir import RunDir

with RunDir(sys.argv[1]).stage("sample"):
    print("started", flush=True)
    time.sleep(300)
```

`stage.sbatch` (replace `NAME` with your checkout directory):

```bash
#!/bin/bash
#SBATCH --job-name=sigterm-check
#SBATCH --partition=normal
#SBATCH --nodes=1
#SBATCH --ntasks=1
set -euo pipefail
source /shared/pyenv/bin/activate
export PYTHONPATH=/shared/data/NAME/src
python -u stage.py "$RUN_DIR"
```

Run it from the directory holding both files, on the login node:

```bash
export PYTHONPATH=/shared/data/NAME/src
RUN_DIR=$(python -m hybrid_patterns.rundir new /shared/data/sigterm-check/runs sample)
export RUN_DIR
JOB=$(sbatch --parsable --output="$RUN_DIR/logs/%j.out" stage.sbatch)
for i in $(seq 60); do   # wait for "started"; give up after 60 s or if the job ended
  grep -q started "$RUN_DIR/logs/$JOB.out" 2>/dev/null && break
  squeue -h -j $JOB | grep -q . || { echo "job ended before starting"; break; }
  sleep 1
done
scancel $JOB; sleep 5
sacct -S now-10minutes -j $JOB -X --format=JobID,State,ExitCode
cat "$RUN_DIR/manifest.json"
```

Expected: `sample` is `failed` with `terminated by signal 15 (SIGTERM)`, and `sacct` shows
`CANCELLED`.

**Result (2026-11-08, Slurm 23.11.9, plain `python` in the `.sbatch` file, no `exec` and no
trap): passed.** The manifest ended `failed` with `terminated by signal 15 (SIGTERM)` and
`sacct` showed `CANCELLED+` with exit code `0:0` (what Slurm reports for a cancelled job).

If the manifest still says `running` on another setup, use `exec python -u stage.py
"$RUN_DIR"` in the `.sbatch` file so Python receives the signal directly, or forward it from
bash:

```bash
python -u stage.py "$RUN_DIR" & PID=$!
trap 'kill -TERM $PID' TERM
wait $PID || true; wait $PID
```

### Still unverified

- The time-limit path: add `#SBATCH --time=00:01:00`, do not cancel, and expect `TIMEOUT` in
  `sacct` and the same `failed` manifest. Python must finish its write before `KillWait`
  (`scontrol show config | grep KillWait`).
- That a stage killed this way blocks an `afterok` dependent. A cancelled job reports exit code
  `0:0`, so a dependent would be cancelled because the job was cancelled, not because of the
  script's exit code. Check it with `submit.sh` and `scancel` on the first job.
- Record the results here once someone has run them.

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
