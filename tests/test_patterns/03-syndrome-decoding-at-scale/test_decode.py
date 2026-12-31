import pytest

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir


def test_calibrate_and_decode_wrappers(tmp_path, generate, calibrate, decode):
    run = RunDir.create(tmp_path, ["generate", "calibrate", "decode"])
    generate._chunkify(
        shots_dir=run.path / "shots",
        chunks_path=run.path / "chunks.json",
        d=3,
        r=1,
        p=0.005,
        shots=200,
        chunk_size=100,
        seed=42,
    )

    calibrate.main(["--run-dir", str(run.path)])
    assert (run.path / "calib.npz").exists()
    assert run.manifest()["stages"]["calibrate"]["status"] == "done"

    # Decode only chunk 1; manifest.json must NOT be touched by the task
    manifest_before = run.manifest_path.read_text()
    decode.main(["--run-dir", str(run.path), "--chunk-id", "1"])
    assert run.manifest_path.read_text() == manifest_before
    assert (run.path / "out" / "1.json").exists()
    assert not (run.path / "out" / "0.json").exists()

    out1 = read_json(run.path / "out" / "1.json")
    assert out1["shots"] == 100
    assert "logical_failures" in out1 and "settings" in out1 and "calib_sha256" in out1
    assert run.tasks("decode")["1"]["status"] == "done"
    assert (run.path / "tasks" / "decode" / "1.provenance.json").exists()

    # Missing chunk 0 must cause summarize() to fail loudly
    with pytest.raises(RuntimeError, match="not done"):
        run.summarize("decode", expected=2)
    assert run.manifest()["stages"]["decode"]["status"] == "failed"

    # Decode chunk 0 and re-summarize -> marks decode done and merges provenance
    decode.main(["--run-dir", str(run.path), "--chunk-id", "0"])
    counts = run.summarize("decode", expected=2)
    assert counts["done"] == 2
    assert run.manifest()["stages"]["decode"]["status"] == "done"
    prov = read_json(run.provenance_path)
    assert set(prov["decode"]["tasks"]) == {"0", "1"}
