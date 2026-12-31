#!/bin/bash
#SBATCH --job-name=pattern1-prepare
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --partition=normal
#SBATCH --time=00:15:00
# --output and the dependency are added by submit.sh (they depend on the run). A
# --partition on the sbatch command line overrides the line above.
set -euo pipefail

source /shared/pyenv/bin/activate
export PYTHONPATH="$SLURM_SUBMIT_DIR/../../src:${PYTHONPATH:-}"

: "${RUN_DIR:?RUN_DIR is required}"
: "${ITERATION:?ITERATION is required}"

# RUN_DIR is exported by submit.sh
python -u sqd_fanout.py --run-dir "$RUN_DIR" --mode prepare --iteration "$ITERATION"