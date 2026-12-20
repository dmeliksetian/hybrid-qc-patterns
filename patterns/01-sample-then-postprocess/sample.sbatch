#!/bin/bash
#SBATCH --job-name=pattern1-sqd-sample
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --partition=normal
#SBATCH --time=00:10:00
# --output and the dependency are added by submit.sh (they depend on the run). A
# --partition on the sbatch command line overrides the line above.
set -euo pipefail

source /shared/pyenv/bin/activate
export PYTHONPATH="$SLURM_SUBMIT_DIR:$SLURM_SUBMIT_DIR/../../../src:${PYTHONPATH:-}"
export HYBRID_BACKEND="${HYBRID_BACKEND:-aer}"

# RUN_DIR is exported by submit.sh
python -u sample.py --run-dir "$RUN_DIR" "$@"