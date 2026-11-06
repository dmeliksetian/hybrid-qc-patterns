# Contributing

Thanks for helping! This project is mentored through QAMP 2026; contributions from
mentees and the wider community are welcome.

## Workflow

1. Open or claim an issue before starting substantial work.
2. Fork, create a branch, make your change.
3. Run `ruff check .` and `pytest` locally.
4. Open a pull request describing the change and how you tested it.
5. Expect review within a few days; weekly project calls cover larger design questions.

## Adding a pattern

Copy `patterns/_template/` to `patterns/NN-your-pattern/` and fill in every section of its
README (problem, Slurm mechanism, tradeoffs, how to run, expected output). A pattern needs:

- a runnable example that works on a simulator,
- hand-written `.sbatch` scripts and a `submit.sh` that chains them (no generated scripts),
- at least one unit test; integration tests on the testbed are marked `@pytest.mark.integration`. See `docs/testing-on-the-testbed.md`.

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
