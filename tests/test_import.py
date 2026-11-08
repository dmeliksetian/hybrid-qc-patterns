import importlib
from importlib import metadata

import pytest

MODULES = ("checkpoint", "rundir", "provenance", "retry")


def test_version_matches_installed_metadata():
    import hybrid_patterns

    assert hybrid_patterns.__version__ == metadata.version("hybrid-qc-patterns")


@pytest.mark.parametrize("name", MODULES)
def test_submodules_import_without_slurm_or_qpu(name):
    # The package promises to import anywhere: no Slurm, credentials or QPU needed.
    assert importlib.import_module(f"hybrid_patterns.{name}")


def test_qiskit_2x():
    import qiskit

    assert int(qiskit.__version__.split(".")[0]) >= 2
