#!/bin/bash
#SBATCH --job-name=fan-work
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --partition=normal
#SBATCH --time=00:10:00
# --array and --output are added by submit.sh (they depend on the run). A --partition on
# the sbatch command line overrides the line above. --time applies to each array task.
set -euo pipefail

# Testbed environment; edit for your site. hybrid_patterns is not installed there,
# so point PYTHONPATH at this checkout's src/ (submit.sh runs from this directory).
source /shared/pyenv/bin/activate
export PYTHONPATH="$SLURM_SUBMIT_DIR/../../src:${PYTHONPATH:-}"

# RUN_DIR is exported by submit.sh; SLURM_ARRAY_TASK_ID selects this task's work.
python -u work.py --run-dir "$RUN_DIR" "$@"
