#!/bin/bash
# submit.sh ROOT [sample.py args...] -- create a run directory under ROOT and submit
# sample.sbatch, then postprocess.sbatch to start only if sample succeeded.
set -euo pipefail
ROOT=${1:?usage: submit.sh ROOT [sample.py args...]}
# Make ROOT absolute before the cd below, so a relative ROOT means "relative to where you are".
case $ROOT in /*) ;; *) ROOT="$PWD/$ROOT" ;; esac
cd "$(dirname "$0")"

PARTITION=${PARTITION:-normal}
QPU_PARTITION=${QPU_PARTITION:-quantum}
QPU_GRES=${QPU_GRES:-qpu:1}
QPU_NAME=${QPU_NAME:-}

# Run directory: manifest.json plus logs/ (Slurm will not create the --output directory).
RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir new "$ROOT" sample postprocess)
# sbatch passes the submit environment to the job, so the stages see RUN_DIR.
export RUN_DIR

SAMPLE_ARGS=(--partition="$PARTITION")
POST_ARGS=(--partition="$PARTITION")
if [ "${HYBRID_BACKEND:-aer}" = "ibm-quantum-compute-service" ]; then
    SAMPLE_ARGS=(--partition="$QPU_PARTITION" --gres="$QPU_GRES")
    if [ -n "$QPU_NAME" ]; then
        SAMPLE_ARGS+=(--qpu="$QPU_NAME")
    fi
fi

SAMPLE=$(sbatch --parsable "${SAMPLE_ARGS[@]}" \
    --output="$RUN_DIR/logs/%j-sample.out" \
    sample.sbatch "${@:2}")

# afterok: run only if sample exited 0.  kill-on-invalid-dep: otherwise cancel instead of
# leaving the job pending forever.
POSTPROCESS=$(sbatch --parsable "${POST_ARGS[@]}" \
    --output="$RUN_DIR/logs/%j-postprocess.out" \
    --dependency=afterok:"$SAMPLE" --kill-on-invalid-dep=yes \
    postprocess.sbatch) || { scancel "$SAMPLE"; exit 1; }

echo "run dir: $RUN_DIR"
echo "sample job: $SAMPLE"
echo "postprocess job: $POSTPROCESS"
