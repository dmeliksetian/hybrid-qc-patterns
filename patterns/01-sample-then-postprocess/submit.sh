#!/bin/bash
# submit.sh ROOT [--fanout] [sample.py args...] -- create a run directory under ROOT
# and submit sample.sbatch + postprocess.sbatch (or the --fanout SQD array chain).
set -euo pipefail
ROOT=${1:?usage: submit.sh ROOT [--fanout] [sample.py args...]}
# Make ROOT absolute before the cd below, so a relative ROOT means "relative to where you are".
case $ROOT in /*) ;; *) ROOT="$PWD/$ROOT" ;; esac
cd "$(dirname "$0")"

FANOUT=0
NUM_ITERATIONS=${HYBRID_SQD_NUM_ITERATIONS:-3}
NUM_BATCHES=${HYBRID_SQD_NUM_BATCHES:-1}
SAMPLES_PER_BATCH=${HYBRID_SQD_SAMPLES_PER_BATCH:-64}
MAX_DAVIDSON_CYCLES=${HYBRID_SQD_MAX_DAVIDSON_CYCLES:-100}
SQD_SEED=${HYBRID_SQD_SQD_SEED:-42}
SAMPLE_ARGS=()

shift
while [ "$#" -gt 0 ]; do
    case "$1" in
        --fanout)
            FANOUT=1
            shift
            ;;
        --num-iterations)
            NUM_ITERATIONS="$2"
            shift 2
            ;;
        --num-batches)
            NUM_BATCHES="$2"
            shift 2
            ;;
        --samples-per-batch)
            SAMPLES_PER_BATCH="$2"
            shift 2
            ;;
        --max-davidson-cycles)
            MAX_DAVIDSON_CYCLES="$2"
            shift 2
            ;;
        --sqd-seed)
            SQD_SEED="$2"
            shift 2
            ;;
        *)
            SAMPLE_ARGS+=("$1")
            shift
            ;;
    esac
done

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

SAMPLE_ARGS_CFG=(--partition="$PARTITION")
POST_ARGS=(--partition="$PARTITION")
if [ "${HYBRID_BACKEND:-aer}" = "ibm-quantum-compute-service" ]; then
    if [ -z "$QPU_NAME" ]; then
        echo "usage: QPU_NAME=<qpu> HYBRID_BACKEND=ibm-quantum-compute-service $0 ROOT [sample.py args...]" >&2
        exit 2
    fi
    SAMPLE_ARGS_CFG=(--partition="$QPU_PARTITION" --gres="$QPU_GRES" --qpu="$QPU_NAME")
fi

SUBMITTED_JOBS=()
cancel_submitted() {
    if [ "${#SUBMITTED_JOBS[@]}" -gt 0 ]; then
        scancel "${SUBMITTED_JOBS[@]}" 2>/dev/null || true
    fi
}

if [ "$FANOUT" -eq 0 ]; then
    # Run directory: manifest.json plus logs/ (Slurm will not create the --output directory).
    RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir new "$ROOT" sample postprocess)
    # sbatch passes the submit environment to the job, so the stages see RUN_DIR.
    export RUN_DIR

    POST_ARGS_SQD=(
        --num-iterations "$NUM_ITERATIONS"
        --num-batches "$NUM_BATCHES"
        --samples-per-batch "$SAMPLES_PER_BATCH"
        --max-davidson-cycles "$MAX_DAVIDSON_CYCLES"
        --seed "$SQD_SEED"
    )

    SAMPLE=$(sbatch --parsable "${SAMPLE_ARGS_CFG[@]}" \
        --output="$RUN_DIR/logs/%j-sample.out" \
        sample.sbatch "${SAMPLE_ARGS[@]}")
    SUBMITTED_JOBS+=("$SAMPLE")

    POSTPROCESS=$(sbatch --parsable "${POST_ARGS[@]}" \
        --output="$RUN_DIR/logs/%j-postprocess.out" \
        --dependency=afterok:"$SAMPLE" --kill-on-invalid-dep=yes \
        postprocess.sbatch "${POST_ARGS_SQD[@]}") || { cancel_submitted; exit 1; }

    echo "run dir: $RUN_DIR"
    echo "sample job: $SAMPLE"
    echo "postprocess job: $POSTPROCESS"
    exit 0
fi

RUN_DIR=$(PYTHONPATH=../../src python -m hybrid_patterns.rundir new "$ROOT" sample)
export RUN_DIR

PYTHONPATH=../../src python - "$RUN_DIR" "$NUM_ITERATIONS" "$NUM_BATCHES" "$SAMPLES_PER_BATCH" "$MAX_DAVIDSON_CYCLES" "$SQD_SEED" <<'PY'
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(".").resolve()))
from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir
from sqd_fanout import fanout_stage_names, write_sqd_config

run = RunDir(Path(sys.argv[1]))
num_iterations = int(sys.argv[2])
num_batches = int(sys.argv[3])
samples_per_batch = int(sys.argv[4])
max_davidson_cycles = int(sys.argv[5])
sqd_seed = int(sys.argv[6])

manifest = read_json(run.manifest_path)
stages = manifest.get("stages", {})
for name in ["sample", *fanout_stage_names(num_iterations)]:
    stages.setdefault(name, {"status": "pending"})
manifest["stages"] = stages
run.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

write_sqd_config(
    run,
    num_iterations=num_iterations,
    num_batches=num_batches,
    samples_per_batch=samples_per_batch,
    max_davidson_cycles=max_davidson_cycles,
    sqd_seed=sqd_seed,
)
PY

SAMPLE=$(sbatch --parsable "${SAMPLE_ARGS_CFG[@]}" \
    --output="$RUN_DIR/logs/%j-sample.out" \
    sample.sbatch "${SAMPLE_ARGS[@]}")
SUBMITTED_JOBS+=("$SAMPLE")

export ITERATION=1
PREP_1=$(sbatch --parsable --partition="$PARTITION" \
    --output="$RUN_DIR/logs/%j-iter-1-prepare.out" \
    --dependency=afterok:"$SAMPLE" --kill-on-invalid-dep=yes \
    prepare.sbatch) || { cancel_submitted; exit 1; }
SUBMITTED_JOBS+=("$PREP_1")

ARRAY_SPEC="0-$((NUM_BATCHES - 1))"
PREV_RED=""

for ((k = 1; k <= NUM_ITERATIONS; k++)); do
    if [ "$k" -eq 1 ]; then
        BATCH_JOB=$(sbatch --parsable --partition="$PARTITION" \
            --array="$ARRAY_SPEC" \
            --output="$RUN_DIR/logs/%A_%a-iter-1-batch.out" \
            --dependency=afterok:"$PREP_1" --kill-on-invalid-dep=yes \
            batch.sbatch) || { cancel_submitted; exit 1; }
        SUBMITTED_JOBS+=("$BATCH_JOB")

        RED_JOB=$(sbatch --parsable --partition="$PARTITION" \
            --output="$RUN_DIR/logs/%j-iter-1-reduce.out" \
            --dependency=afterany:"$BATCH_JOB" --kill-on-invalid-dep=yes \
            reduce.sbatch) || { cancel_submitted; exit 1; }
        SUBMITTED_JOBS+=("$RED_JOB")
    else
        export ITERATION="$k"

        BATCH_JOB=$(sbatch --parsable --partition="$PARTITION" \
            --array="$ARRAY_SPEC" \
            --output="$RUN_DIR/logs/%A_%a-iter-${k}-batch.out" \
            --dependency=afterok:"$PREV_RED" --kill-on-invalid-dep=yes \
            batch.sbatch) || { cancel_submitted; exit 1; }
        SUBMITTED_JOBS+=("$BATCH_JOB")

        RED_JOB=$(sbatch --parsable --partition="$PARTITION" \
            --output="$RUN_DIR/logs/%j-iter-${k}-reduce.out" \
            --dependency=afterany:"$BATCH_JOB",afterok:"$PREV_RED" --kill-on-invalid-dep=yes \
            reduce.sbatch) || { cancel_submitted; exit 1; }
        SUBMITTED_JOBS+=("$RED_JOB")
    fi
    PREV_RED="$RED_JOB"
done

echo "run dir: $RUN_DIR"
echo "sample job: $SAMPLE"
echo "prepare-1 job: $PREP_1"
echo "final reduce job: $PREV_RED"
