"""Helpers for hybrid quantum-classical workflow patterns on Slurm."""

__version__ = "0.0.1"

# Planned modules (see docs/design.md):
#   checkpoint  - save/load loop state so chained jobs can resume
#   provenance  - record backend, versions, job ids alongside results
#   slurm       - render sbatch scripts from templates
#   retry       - bounded retries with backoff around QPU calls
