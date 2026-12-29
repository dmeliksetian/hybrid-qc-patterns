#!/bin/bash
# submit.sh ROOT [sbatch args...] -- create a run directory under ROOT, write the initial
# checkpoint.json, and submit optimize.sbatch.
# submit.sh --resume RUN_DIR [sbatch args...] -- resubmit optimize.sbatch for an existing
# run directory, continuing from its checkpoint.json.
# Environment variables:
#   PARTITION       Slurm partition override (default: normal).
#   MAX_ITERATIONS  Iteration limit for new runs only (default: state.DEFAULT_MAX_ITERATIONS).
#   RUN_ID          Optional run directory name for new runs only (default: UTC timestamp).
set -euo pipefail
USAGE="usage: submit.sh ROOT [sbatch args...] | submit.sh --resume RUN_DIR [sbatch args...]"
if [ "${1:-}" = "--resume" ]; then
    RUN_DIR=${2:-}
    case $RUN_DIR in
        ""|-*)
            echo "$USAGE" >&2
            exit 2
            ;;
    esac
    if [ -n "${MAX_ITERATIONS:-}" ]; then
        echo "MAX_ITERATIONS cannot be set with --resume (it is stored in checkpoint.json)" >&2
        exit 2
    fi
    if [ -n "${RUN_ID:-}" ]; then
        echo "RUN_ID cannot be set with --resume" >&2
        exit 2
    fi
    # Resolve relative paths from the caller's directory before changing directories.
    case $RUN_DIR in /*) ;; *) RUN_DIR="$PWD/$RUN_DIR" ;; esac
    SBATCH_ARGS=("${@:3}")
    MODE=resume
else
    ROOT=${1:-}
    case $ROOT in
        ""|-*)
            echo "$USAGE" >&2
            exit 2
            ;;
    esac
    # Resolve relative run roots from the caller's directory before changing directories.
    case $ROOT in /*) ;; *) ROOT="$PWD/$ROOT" ;; esac
    SBATCH_ARGS=("${@:2}")
    MODE=new
fi
cd "$(dirname "$0")"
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

if [ "$MODE" = "resume" ]; then
    RUN_DIR=$(PYTHONPATH=../../src python -c '
import sys
from pathlib import Path

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir
from state import CHECKPOINT_FILE, STAGE, validate_checkpoint

run = RunDir(Path(sys.argv[1]).resolve())
if not run.manifest_path.is_file():
    sys.exit(f"manifest.json not found in {run.path}")
if not run.logs_dir.is_dir():
    sys.exit(f"logs directory not found in {run.path}")
checkpoint_path = run.path / CHECKPOINT_FILE
if not checkpoint_path.is_file():
    sys.exit(f"{CHECKPOINT_FILE} not found in {run.path}")

try:
    manifest = run.manifest()
except (OSError, ValueError) as exc:
    sys.exit(f"invalid manifest.json in {run.path}: {exc}")

if not isinstance(manifest, dict) or manifest.get("run_id") != run.run_id:
    sys.exit(f"manifest.json run_id does not match {run.run_id!r}")
stages = manifest.get("stages")
if not isinstance(stages, dict) or not isinstance(stages.get(STAGE), dict):
    sys.exit(f"manifest.json is missing stage {STAGE!r}")

status = stages[STAGE].get("status")
if status == "running":
    sys.exit(f"stage {STAGE!r} is still running in {run.path}; stop it before resuming")
if status == "done" and run.result_path.is_file():
    sys.exit(f"run {run.path} is already complete")

try:
    validate_checkpoint(read_json(checkpoint_path), run.run_id)
except (OSError, ValueError) as exc:
    sys.exit(f"invalid {CHECKPOINT_FILE} in {run.path}: {exc}")
print(run.path)' "$RUN_DIR")
else
    RUN_DIR=$(PYTHONPATH=../../src python -c '
import sys
from pathlib import Path

from hybrid_patterns.checkpoint import atomic_write_json
from hybrid_patterns.rundir import RunDir
from state import CHECKPOINT_FILE, DEFAULT_MAX_ITERATIONS, STAGE, initial_checkpoint

max_iter_raw = sys.argv[2]
if max_iter_raw == "":
    max_iterations = DEFAULT_MAX_ITERATIONS
else:
    try:
        max_iterations = int(max_iter_raw)
    except ValueError:
        sys.exit("max_iterations must be a positive integer")
    if max_iterations <= 0:
        sys.exit("max_iterations must be a positive integer")

run_id_raw = sys.argv[3]
if run_id_raw == "":
    run_id = None
else:
    if run_id_raw in (".", "..") or any(c in run_id_raw for c in "/\\\0"):
        sys.exit(f"invalid run_id: {run_id_raw!r}")
    run_id = run_id_raw

try:
    run = RunDir.create(Path(sys.argv[1]).resolve(), [STAGE], run_id=run_id)
except FileExistsError as exc:
    sys.exit(f"run directory already exists: {exc.filename or exc}")

atomic_write_json(
    run.path / CHECKPOINT_FILE,
    initial_checkpoint(run.run_id, max_iterations=max_iterations),
)
print(run.path)' "$ROOT" "${MAX_ITERATIONS:-}" "${RUN_ID:-}")
fi

# Exported, not --export=ALL,...: see examples/two_stage_chain/submit.sh.
export RUN_DIR

OPTIMIZE=$(sbatch --parsable --partition="$PARTITION" \
    --output="$RUN_DIR/logs/%j-optimize.out" \
    ${SBATCH_ARGS[@]+"${SBATCH_ARGS[@]}"} \
    optimize.sbatch)

echo "run dir: $RUN_DIR"
echo "optimize job: $OPTIMIZE"
