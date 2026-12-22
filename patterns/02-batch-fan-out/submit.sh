#!/bin/bash
# submit.sh ROOT [CHUNK_SIZE] [work.py args...] -- create a run directory under ROOT, submit
# work.sbatch as a job array, then collect.sbatch once the whole array has ended
# (afterany): collect always runs and summarize decides whether every task succeeded.
set -euo pipefail
ROOT=${1:?usage: submit.sh ROOT [CHUNK_SIZE] [work.py args...]}
# Resolve relative run roots from the caller's directory before changing directories.
case $ROOT in /*) ;; *) ROOT="$PWD/$ROOT" ;; esac
cd "$(dirname "$0")"
CHUNK_SIZE=${2:-5}
PARTITION=${PARTITION:-normal}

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

RUN_SETUP=$(PYTHONPATH=../../src python -c '
import sys
from math import ceil

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir

from sweep import STAGE, sweep_grid

chunk_size = int(sys.argv[2])
if chunk_size <= 0:
    sys.exit("chunk size must be a positive integer")

grid = sweep_grid(chunk_size)
run = RunDir.create(sys.argv[1], [STAGE, "collect"])
atomic_write_json(run.path / "grid.json", grid)
print(ceil(len(grid["points"]) / chunk_size), run.path)' "$ROOT" "$CHUNK_SIZE")
read -r NUM_TASKS RUN_DIR <<< "$RUN_SETUP"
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
