import importlib.util
from pathlib import Path

import pytest

PATTERN = Path(__file__).resolve().parents[3] / "patterns" / "03-syndrome-decoding-at-scale"


def _load_generate():
    spec = importlib.util.spec_from_file_location("pattern03_generate", PATTERN / "generate.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


generate = _load_generate()


def test_gen_rep_code_structure():
    qc = generate._gen_rep_code(d=5, r=4)
    assert qc.num_qubits == 9
    assert qc.num_clbits == 21
    assert [reg.name for reg in qc.qregs] == ["data", "anc"]
    assert [reg.name for reg in qc.cregs] == ["syn_0", "syn_1", "syn_2", "syn_3", "readout"]
    ops = qc.count_ops()
    assert ops["cx"] == 32
    assert ops["id"] == 20
    assert ops["reset"] == 16
    assert ops["measure"] == 21
    assert ops["delay"] == 8

def test_si1000_noise():
    assert generate._si1000_noise(0.0)
    nm = generate._si1000_noise(p=0.005)
    for inst in "cx", "delay", "id", "measure", "reset":
        assert inst in nm.noise_instructions


@pytest.mark.parametrize(("d", "r"), [(1, 2), (3, 0)])
def test_gen_rep_code_rejects_invalid_params(d, r):
    with pytest.raises(ValueError):
        generate._gen_rep_code(d, r)

@pytest.mark.parametrize("p", [-0.01, 0.3])
def test_si1000_noise_rejects_invalid_params(p):
    with pytest.raises(ValueError):
        generate._si1000_noise(p)
