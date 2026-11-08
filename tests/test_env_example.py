import re
from pathlib import Path

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


def test_env_example_has_names_only():
    """.env.example may list variable names but must never carry a value."""
    lines = ENV_EXAMPLE.read_text().splitlines()
    for number, line in enumerate(lines, start=1):
        # Catch a value anywhere, comments included: "=" followed by a non-space character.
        assert not re.search(r"=\s*\S", line), f".env.example line {number} has a value: {line!r}"
        if line.strip() and not line.lstrip().startswith("#"):
            assert re.fullmatch(r"[A-Z][A-Z0-9_]*=", line), f"unexpected line {number}: {line!r}"


def test_env_example_lists_the_documented_names():
    names = {line[:-1] for line in ENV_EXAMPLE.read_text().splitlines() if line.endswith("=")}
    assert {"HYBRID_BACKEND", "QRMI_IBM_QCS_IAM_APIKEY"} <= names
