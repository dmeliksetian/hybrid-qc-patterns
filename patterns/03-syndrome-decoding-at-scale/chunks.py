import json
from pathlib import Path

import numpy as np


def _load_manifest(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        chunks = json.load(f)
    d, r, p = int(chunks[0]["d"]), int(chunks[0]["r"]), float(chunks[0]["p"])
    for c in chunks:
        if (int(c["d"]), int(c["r"]), float(c["p"])) != (d, r, p):
            raise ValueError(f"Mixed config in chunks.json: expected {(d, r, p)}, got {c}")
    return chunks, d, r, p


def _load_aer_chunk(path: Path):
    with np.load(path) as data:
        return data["detectors"], data["observables"]
