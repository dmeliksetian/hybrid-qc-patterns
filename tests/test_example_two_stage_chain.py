import importlib.util
import subprocess
import sys
from pathlib import Path

from hybrid_patterns.checkpoint import read_json
from hybrid_patterns.rundir import RunDir

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "two_stage_chain"


def test_local_run_produces_result(tmp_path):
    subprocess.run(
        [sys.executable, str(EXAMPLE / "submit.py"), "--root", str(tmp_path)], check=True
    )
    (run_path,) = tmp_path.iterdir()
    run = RunDir(run_path)
    statuses = {s: e["status"] for s, e in run.manifest()["stages"].items()}
    assert statuses == {"sample": "done", "postprocess": "done"}
    result = read_json(run.result_path)
    assert result["ghz_weight"] == 1.0
    assert result["parity_expectation"] == 1.0
    assert set(read_json(run.provenance_path)) == {"sample", "postprocess"}


def test_sample_refuses_overwrite(tmp_path):
    run = RunDir.create(tmp_path, ["sample", "postprocess"])
    cmd = [sys.executable, str(EXAMPLE / "sample.py"), "--run-dir", str(run.path)]
    subprocess.run(cmd, check=True)
    assert subprocess.run(cmd, check=False).returncode != 0
    assert subprocess.run([*cmd, "--force"], check=False).returncode == 0


def _load_submit():
    spec = importlib.util.spec_from_file_location("tsc_submit", EXAMPLE / "submit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSbatch:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        jid = 100 + len(self.calls)
        return type("R", (), {"returncode": 0, "stdout": f"{jid}\n", "stderr": ""})()


def test_slurm_chain_scripts_and_dependencies(tmp_path):
    submit = _load_submit()
    run = RunDir.create(tmp_path, submit.STAGES)
    fake = FakeSbatch()

    assert submit.run_slurm(run, "normal", runner=fake) == ["101", "102"]

    sample_sh = run.scripts_dir / "sample.sbatch"
    post_sh = run.scripts_dir / "postprocess.sbatch"
    assert fake.calls[0] == ["sbatch", "--parsable", str(sample_sh)]
    assert fake.calls[1] == [
        "sbatch", "--parsable", "--dependency=afterok:101", "--kill-on-invalid-dep=yes",
        str(post_sh),
    ]
    for stage, script in (("sample", sample_sh), ("postprocess", post_sh)):
        text = script.read_text()
        assert text.startswith("#!/bin/bash\n")
        assert "#SBATCH --partition=normal" in text
        assert f"#SBATCH --job-name=tsc-{stage}" in text
        assert f"#SBATCH --output={run.logs_dir}/%j-{stage}.out" in text
        assert "set -euo pipefail" in text
        assert f"export PYTHONPATH={submit.SRC}" in text
        assert f"{stage}.py" in text and f"--run-dir {run.path}" in text
    # the log directory must exist before Slurm opens --output
    assert run.logs_dir.is_dir()
