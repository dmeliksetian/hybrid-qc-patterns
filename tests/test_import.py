def test_import():
    import hybrid_patterns

    assert hybrid_patterns.__version__


def test_qiskit_2x():
    import qiskit

    assert int(qiskit.__version__.split(".")[0]) >= 2
