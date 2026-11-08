#!/bin/bash
# submit.sh ROOT [NUM_TASKS] [work.py args...] -- create a run directory under ROOT, submit
# work.sbatch as a job array, then collect.sbatch once the whole array has ended
# (afterany): collect always runs and summarize decides whether every task succeeded.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=${1:?usage: submit.sh ROOT [NUM_TASKS] [work.py args...]}
NUM_TASKS=${2:-8}
PARTITION=${PARTITION:-normal}

RUN_DIR=$(PYTHONPATH=../../src python -c '
import sys
from hybrid_patterns.rundir import RunDir
print(RunDir.create(sys.argv[1], ["fanout", "collect"]).path)' "$ROOT")
# Exported, not --export=ALL,...: see examples/two_stage_chain/submit.sh.
export RUN_DIR NUM_TASKS

# Array tasks 0..NUM_TASKS-1; %4 caps how many run at once.
WORK=$(sbatch --parsable --partition="$PARTITION" \
    --array=0-$((NUM_TASKS - 1))%4 \
    --output="$RUN_DIR/logs/%A_%a-work.out" \
    work.sbatch "${@:3}")

# afterany on an array waits for every task to end, whatever its exit code, so collect always
# runs and summarize records any failure in the manifest (collect then exits non-zero).
# afterany cannot become unsatisfiable, so --kill-on-invalid-dep is not needed.
COLLECT=$(sbatch --parsable --partition="$PARTITION" \
    --output="$RUN_DIR/logs/%j-collect.out" \
    --dependency=afterany:"$WORK" \
    collect.sbatch) || { scancel "$WORK"; exit 1; }

echo "run dir: $RUN_DIR"
echo "work job: $WORK"
echo "collect job: $COLLECT"
