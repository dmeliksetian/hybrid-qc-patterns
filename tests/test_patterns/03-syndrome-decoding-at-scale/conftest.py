import importlib.util
import sys
from pathlib import Path

import pytest

PATTERN = Path(__file__).resolve().parents[3] / "patterns" / "03-syndrome-decoding-at-scale"


def _load(name: str):
    mod_name = f"pattern03_{name}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]

    path = PATTERN / f"{name}.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod

    added = str(PATTERN) not in sys.path
    if added:
        sys.path.insert(0, str(PATTERN))
    try:
        spec.loader.exec_module(mod)
    finally:
        if added:
            sys.path.remove(str(PATTERN))
    return mod


@pytest.fixture(scope="session")
def tanner():
    return _load("tanner")


@pytest.fixture(scope="session")
def bplsd():
    return _load("bplsd")


@pytest.fixture(scope="session")
def generate():
    return _load("generate")


@pytest.fixture(scope="session")
def calibrate():
    return _load("calibrate")


@pytest.fixture(scope="session")
def decode():
    return _load("decode")
