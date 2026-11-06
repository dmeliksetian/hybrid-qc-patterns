#!/bin/bash
# submit.sh ROOT [sample.py args...] -- create a run directory under ROOT and submit
# sample.sbatch, then postprocess.sbatch to start only if sample succeeded.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=${1:?usage: submit.sh ROOT [sample.py args...]}
PARTITION=${PARTITION:-normal}

# Run directory: manifest.json plus logs/ (Slurm will not create the --output directory).
RUN_DIR=$(PYTHONPATH=../../src python -c '
import sys
from hybrid_patterns.rundir import RunDir
print(RunDir.create(sys.argv[1], ["sample", "postprocess"]).path)' "$ROOT")
# sbatch passes the submit environment to the job, so the stages see RUN_DIR.
# (Not --export=ALL,RUN_DIR=...: that makes slurmd fetch the user env, which crashes
# slurmd on the testbed with "clone: Operation not permitted".)
export RUN_DIR

SAMPLE=$(sbatch --parsable --partition="$PARTITION" \
    --output="$RUN_DIR/logs/%j-sample.out" \
    sample.sbatch "${@:2}")

# afterok: run only if sample exited 0.  kill-on-invalid-dep: otherwise cancel instead of
# leaving the job pending forever.
POSTPROCESS=$(sbatch --parsable --partition="$PARTITION" \
    --output="$RUN_DIR/logs/%j-postprocess.out" \
    --dependency=afterok:"$SAMPLE" --kill-on-invalid-dep=yes \
    postprocess.sbatch) || { scancel "$SAMPLE"; exit 1; }

echo "run dir: $RUN_DIR"
echo "sample job: $SAMPLE"
echo "postprocess job: $POSTPROCESS"
