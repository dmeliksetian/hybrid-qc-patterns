# hybrid-qc-patterns

Hybrid Workflow Patterns for Qiskit Developers: a catalog of tested, copy-adaptable
patterns for running hybrid quantum-classical workloads on Slurm-managed HPC systems,
plus a small helper library (`hybrid_patterns`) that handles the plumbing.

> Status: early skeleton, started as a Qiskit Advocate Mentorship Program (QAMP 2026) project.

## Patterns

| # | Pattern | Slurm mechanism | Status |
|---|---------|-----------------|--------|
| 1 | Sample, then post-process (SQD/Dice-style) | dependency chain (`--dependency=afterok`) | MVP |
| 2 | Batch fan-out | job arrays | MVP |
| 3 | Variational loop | one allocation vs chained jobs with checkpoints | planned |
| 4 | Error-mitigation wrapper | wraps patterns 1-3 | stretch |

Patterns deliberately avoid Qiskit Runtime sessions, so Open Plan users can run everything.

## Layout

```
src/hybrid_patterns/   helper library: checkpointing, provenance, Slurm script rendering, retries
patterns/              one directory per pattern (copy _template/ to start a new one)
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
pytest
```

Requires Python 3.10+ and Qiskit 2.x.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

Apache-2.0. See [LICENSE](LICENSE).

This repository links to, but does not copy code from, GPL-licensed projects such as
`qiskit-community/spank-plugins`.
