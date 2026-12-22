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

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || true)
if [ -n "$REPO_ROOT" ]; then
    HYBRID_GIT_COMMIT=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || true)
    if [ -n "$HYBRID_GIT_COMMIT" ]; then
        export HYBRID_GIT_COMMIT
        if STATUS_OUT=$(git -C "$REPO_ROOT" status --porcelain 2>/dev/null); then
            if [ -n "$STATUS_OUT" ]; then
                export HYBRID_GIT_DIRTY=1
            else
                export HYBRID_GIT_DIRTY=0
            fi
        fi
    fi
fi

# Run directory: manifest.json plus logs/ (Slurm will not create the --output directory).
RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir new "$ROOT" sample postprocess)
# sbatch passes the submit environment to the job, so the stages see RUN_DIR.
export RUN_DIR

SAMPLE_ARGS=(--partition="$PARTITION")
POST_ARGS=(--partition="$PARTITION")
if [ "${HYBRID_BACKEND:-aer}" = "ibm-quantum-compute-service" ]; then
    if [ -z "$QPU_NAME" ]; then
        echo "usage: QPU_NAME=<qpu> HYBRID_BACKEND=ibm-quantum-compute-service $0 ROOT [sample.py args...]" >&2
        exit 2
    fi
    SAMPLE_ARGS=(--partition="$QPU_PARTITION" --gres="$QPU_GRES" --qpu="$QPU_NAME")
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
