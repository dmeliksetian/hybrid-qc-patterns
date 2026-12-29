#!/bin/bash
#SBATCH --job-name=optimize
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --partition=normal
#SBATCH --time=00:10:00
# --output is added by submit.sh (it depends on the run). A --partition or --time
# on the sbatch command line overrides the lines above.
set -euo pipefail

# Testbed environment; edit for your site. hybrid_patterns is not installed there,
# so point PYTHONPATH at this checkout's src/ (submit.sh runs from this directory).
source /shared/pyenv/bin/activate
export PYTHONPATH="$SLURM_SUBMIT_DIR/../../src:${PYTHONPATH:-}"

# RUN_DIR is exported by submit.sh. Use exec so Python receives SIGTERM directly on
# Slurm timeout or scancel and RunDir.stage can record the failure in manifest.json.
exec python -u optimize.py --run-dir "$RUN_DIR"
