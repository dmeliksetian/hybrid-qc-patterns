# hybrid-qc-patterns

Hybrid Workflow Patterns for Qiskit Developers: a catalog of tested, copy-adaptable
patterns for running hybrid quantum-classical workloads on Slurm-managed HPC systems,
plus a small helper library (`hybrid_patterns`) that handles the plumbing.

> Status: early and under active development, started as a Qiskit Advocate Mentorship Program (QAMP 2026) project.

**New here?** Start with [ONBOARDING.md](ONBOARDING.md): access, setup, and a reading order for
your first day. See also the [glossary](docs/glossary.md) and the
[architecture sketch](docs/architecture.md).

## Patterns

| # | Pattern | Slurm mechanism | Status |
|---|---------|-----------------|--------|
| 1 | Sample, then post-process (SQD/Dice-style) | dependency chain (`--dependency=afterok`) | MVP |
| 2 | Batch fan-out | job arrays | MVP |
| 3 | Sample syndromes, decode at scale | job array over shot chunks | in progress |
| 4 | Variational loop | one allocation vs chained jobs with checkpoints | in progress |
| 5 | Error-mitigation wrapper | wraps patterns 1-4 | stretch |
| 6 | Decompose, route, reassemble | arrays plus one multi-circuit QPU job, retrieved later | proposed |

**Sessions policy.** Open Plan users cannot submit Qiskit Runtime session jobs, but some
algorithms need sessions. So every example is either *hardware-eligible* (no session; runs on a
simulator and on hardware, including Open Plan) or *simulator-only* (needs a session; developed,
tested and validated on a simulator, and not run on Open Plan hardware). Test and validate on a
simulator first; only try non-session algorithms on hardware. See
[docs/execution-classes.md](docs/execution-classes.md). Patterns 1 and 2 are hardware-eligible.

## Layout

```
src/hybrid_patterns/   helper library: run directory, checkpointing, provenance, retries
patterns/              one directory per pattern (copy _template/ to start a new one)
examples/              small runnable samples (examples/two_stage_chain: sample -> postprocess)
tests/                 unit tests (simulators only; run in CI)
docs/                  design notes, helper guide (docs/helpers.md), testbed instructions
```

## Testbed

Integration tests target the
[slurm-qiskit-cluster](https://github.com/dmeliksetian/slurm-qiskit-cluster) testbed
(QRMI + SPANK plugins). Unit tests need only a simulator. How to run the integration
tests: [docs/testing-on-the-testbed.md](docs/testing-on-the-testbed.md).

## Install (development)

```bash
pip install -e ".[dev]"
ruff check .
pytest
```

CI runs both on every pull request and on pushes to `main`, across Python 3.10, 3.12 and 3.13 and
Qiskit 2.6.2 (the minimum) and the latest 2.x. Integration tests (`-m integration`) need the Slurm testbed
and are not run in CI.

Requires Python 3.10+ and Qiskit 2.x. The Aer simulator is an optional extra
(`pip install -e ".[sim]"`; the `dev` extra includes it). The examples that exist today use
Qiskit's built-in `StatevectorSampler` and do not need it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

Apache-2.0. See [LICENSE](LICENSE).

This repository links to, but does not copy code from, GPL-licensed projects such as
`qiskit-community/spank-plugins`.
