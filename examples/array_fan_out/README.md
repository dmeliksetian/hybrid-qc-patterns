# Example: job-array fan-out

This example evaluates a depth-1 QAOA Max-Cut circuit on a local Aer simulator. It sweeps
16 pairs of angles `(gamma, beta)` and minimizes the negative expected cut. Each worker
evaluates one chunk of angle pairs in a single Estimator call.

## Run locally

From the repository root, install the simulator dependencies and run the sweep:

```bash
python -m pip install -e ".[sim]"
python examples/array_fan_out/run_local.py --root /tmp/hybrid-runs --chunk-size 5
```

The driver runs the workers in order and then runs collect. A chunk size of 5 splits the
16 points into four tasks containing 5, 5, 5, and 1 point. The defaults are 5 points per
chunk and 256 shots.

## Run on Slurm

```bash
# Root on the shared filesystem; a relative root is taken relative to your current directory.
examples/array_fan_out/submit.sh /shared/data/hybrid-runs 8 --shots 512
```

The first argument is the shared run root. The optional second argument is the chunk size.
Here, `submit.sh` submits two array tasks of eight points each. It schedules collect with
an `afterany` dependency so that collect runs even if a worker fails.

## Run files

Both entry points create `<root>/<run_id>/` and write the ordered sweep points and chunk
size to `grid.json`. Task IDs start at zero. Task `i` starts at point `i * chunk_size`,
evaluates up to `chunk_size` points, and writes its estimates to `out/<i>.json`. Its status
goes in `tasks/chunk/<i>.json`.

Collect checks every expected task and updates `manifest.json`. On success, it writes
`result.json` with the landscape in `grid` and the point with the lowest estimated
objective in `best_point`. If a task fails or is missing, collect exits non-zero and
records its ID in the manifest under `stages.chunk.not_done`.

See the [Batch fan-out pattern](../../patterns/02-batch-fan-out/README.md) for the workflow design.
