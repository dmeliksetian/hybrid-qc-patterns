#!/bin/bash
#SBATCH --job-name=fan-collect
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
# --partition, --output and the dependency are added by submit.sh.
set -euo pipefail

source /shared/pyenv/bin/activate
export PYTHONPATH="$SLURM_SUBMIT_DIR/../../src:${PYTHONPATH:-}"

# RUN_DIR and NUM_TASKS are exported by submit.sh
python -u collect.py --run-dir "$RUN_DIR" --num-tasks "$NUM_TASKS"
