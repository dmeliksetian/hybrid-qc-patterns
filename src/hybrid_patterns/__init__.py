"""Helpers for hybrid quantum-classical workflow patterns on Slurm."""

__version__ = "0.0.1"

# Modules:
#   checkpoint  - atomic JSON writes/reads shared by chained jobs
#   rundir      - run directory layout and per-stage status (manifest.json)
#   provenance  - record backend, versions, job ids alongside results
#   retry       - bounded retries with backoff around QPU submission
