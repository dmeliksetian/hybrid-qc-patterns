"""
Unit tests for seeded XX+YY brickwork circuit and sampling helper.
"""

import sys
from importlib import util
from pathlib import Path

import pytest

SRC = (
    Path(__file__).resolve().parents[3]
    / "patterns"
    / "01-sample-then-postprocess"
    / "sampling.py"
)
spec = util.spec_from_file_location("pattern01_sampling", SRC)
sampling_mod = util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
sys.modules[spec.name] = sampling_mod
spec.loader.exec_module(sampling_mod)


def test_same_seed_gives_identical_counts():
    counts_a = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=3,
        nelec=(1, 1),
        num_layers=2,
        shots=256,
        seed=123,
    )
    counts_b = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=3,
        nelec=(1, 1),
        num_layers=2,
        shots=256,
        seed=123,
    )
    assert counts_a == counts_b
    assert sum(counts_a.values()) == 256


def test_noise_off_conserves_particle_number():
    nelec = (1, 1)
    expected_weight = sum(nelec)
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=3,
        nelec=nelec,
        num_layers=3,
        shots=512,
        seed=42,
        two_qubit_depolarizing_prob=None,
    )
    assert counts
    for bitstring, count in counts.items():
        assert count > 0
        assert bitstring.count("1") == expected_weight


def test_noise_on_produces_particle_number_voilations():
    nelec = (1, 1)
    expected_weight = sum(nelec)
    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=3,
        nelec=nelec,
        num_layers=3,
        shots=2048,
        seed=42,
        two_qubit_depolarizing_prob=0.25,
    )
    violations = [
        bitstring for bitstring in counts if bitstring.count("1") != expected_weight
    ]
    assert len(violations) > 0


def test_bitstring_places_qubit_zero_on_the_right():
    # 1 spatial orbital -> 2 qubits: q0 (alpha) is rightmost, q1 (beta) is leftmost
    qc = sampling_mod.build_xx_plus_yy_brickwork_circuit(
        num_orbitals=1,
        nelec=(1, 0),
        num_layers=1,
        seed=7,
    )
    assert qc.num_qubits == 2
    counts = sampling_mod.sample_circuit_counts(qc, shots=64, seed=7)
    assert list(counts.keys()) == ["01"]


def test_noise_model_error_propagates_instead_of_silent_fallback(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("injected noise error")

    monkeypatch.setattr(sampling_mod, "depolarizing_error", _boom)
    with pytest.raises(RuntimeError, match="injected noise error"):
        sampling_mod._build_two_qubit_noise_model(0.1)


def test_custom_sampler_parameter_overrides_default():
    seen: list[tuple[int, int | None]] = []

    def fake_sampler(circuit, shots, seed, noise_prob):
        seen.append((shots, seed))
        return {"1010": shots}

    counts = sampling_mod.sample_siam_brickwork_counts(
        num_orbitals=2,
        nelec=(1, 1),
        shots=64,
        seed=9,
        sampler=fake_sampler,
    )
    assert seen == [(64, 9)]
    assert counts == {"1010": 64}


def test_invalid_inputs_raise_value_error():
    with pytest.raises(ValueError):
        sampling_mod.sample_siam_brickwork_counts(3, (4, 1))
    
    with pytest.raises(ValueError):
        sampling_mod.sample_siam_brickwork_counts(3, (1, 1), shots=0)

    with pytest.raises(ValueError):
        sampling_mod.sample_siam_brickwork_counts(
            3, (1, 1), two_qubit_depolarizing_prob=-0.1
        )

    with pytest.raises(ValueError):
        sampling_mod.sample_siam_brickwork_counts(3, (1, 1), backend="unknown")