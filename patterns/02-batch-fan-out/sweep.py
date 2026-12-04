"""Shared grid and stage name for the QAOA sweep."""

from itertools import product
from math import pi

STAGE = "chunk"


def sweep_grid(chunk_size):
    """Build the grid file data with gamma rows and beta columns."""
    gamma_values = [i * pi / 4 for i in range(4)]
    beta_values = [i * pi / 16 for i in range(4)]
    return {
        "shape": [len(gamma_values), len(beta_values)],
        "chunk_size": chunk_size,
        "points": list(product(gamma_values, beta_values)),
    }
