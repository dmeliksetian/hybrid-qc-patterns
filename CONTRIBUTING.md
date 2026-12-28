# Contributing

Thanks for helping! This project is mentored through QAMP 2026. Contributions currently come
from the project's mentees and maintainers.

## Workflow

1. **Pick or claim an issue.** Comment "I'll take this" and wait for the mentor to assign it to
   you. Do not start a task someone else holds.
2. **Create a branch in this repository** from an up-to-date `main`, named
   `<your-github-name>/<issue-number>-<short-topic>`, for example
   `your-name/12-siam-hamiltonian`. Never commit to `main`; it is protected.
3. **Commit in small steps**, each with a clear message that says what changed and why.
4. **Run `ruff check .` and `pytest` locally** before you push. Both must pass.
5. **Push your branch and open a pull request** against `main`. Fill in the PR template
   checklist. Opening a **draft** pull request early is a good way to ask for feedback. Tell the
   mentor when it is ready for review.
6. **Review.** The mentor is the only approver. Every change needs the mentor's approval before
   it can be merged into `main`, and pushing directly to `main` is not allowed. Mentees do not
   merge their own work.
7. **Expect a first response within** 2 working days. Larger design questions are
   discussed in the weekly call.

## When you are stuck

Ask early, in the project channel on Discord, or in a
[GitHub issue](https://github.com/dmeliksetian/hybrid-qc-patterns/issues) if you are
not on the project team. Say what you were trying to do, what you tried, and paste the exact
error text (remove any credentials first). A question asked after 30 minutes of being stuck is better than one asked
after two days.

## Adding a pattern

Copy `patterns/_template/` to `patterns/NN-your-pattern/` and fill in every section of its
README (problem, Slurm mechanism, tradeoffs, how to run, expected output). A pattern needs:

- a runnable example that works on a simulator,
- hand-written `.sbatch` scripts and a `submit.sh` that chains them (no generated scripts),
- at least one unit test; integration tests on the testbed are marked `@pytest.mark.integration`. See `docs/testing-on-the-testbed.md`.

## What belongs in the library and what in an example

- **Library (`src/hybrid_patterns/`)**: a new function, or a change in the behavior of an
  existing one, needs a short design note and the mentor's approval **before** you write the
  code. Other patterns depend on the library, so changes there affect everyone.
- **Examples and pattern READMEs**: you can propose these directly, with a pull request or a
  draft pull request.

## Code conventions

- `ruff` is the only enforced style (`ruff check .`). Fix what it reports; do not argue with it.
- Use type hints on new public functions.
- Give every public function a one-line docstring, and a longer one when its behavior is not
  obvious.
- Tests live in `tests/`. They use simulators only, unless marked `@pytest.mark.integration`
  (those need the Slurm testbed and are not run in CI).
- Prefer small functions over clever ones.

### How to write a test

This is an existing test from `tests/test_library.py`. A test is a plain function whose name
starts with `test_`; it uses `assert`, and `pytest.raises` for an expected error. `tmp_path` is
a pytest fixture that gives you a fresh empty directory.

```python
import pytest

from hybrid_patterns.checkpoint import atomic_write_json, read_json


def test_atomic_write_failure_keeps_old_file(tmp_path):
    path = tmp_path / "x.json"
    atomic_write_json(path, {"a": 1})
    with pytest.raises(TypeError):
        atomic_write_json(path, {"a": object()})
    assert read_json(path) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]
```

Run one test with `pytest tests/test_library.py -k atomic_write_failure`.

## Rules

- Sessions: Open Plan cannot submit session jobs. Algorithms that need a session are allowed
  but are *simulator-only*: develop, test and validate them on a simulator and never run them
  on Open Plan hardware. Only non-session algorithms are tried on hardware. Declare the class
  in your pattern README; see `docs/execution-classes.md`.
- No credentials in the repo. Use environment variables.
- Do not copy code from GPL-licensed projects (for example spank-plugins); link to them instead.
- Keep Qiskit 2.x compatibility; avoid deprecated APIs.

## License

By contributing you agree your work is released under Apache-2.0.
