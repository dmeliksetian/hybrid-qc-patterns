# Onboarding: your first day

This page gets you from "invited" to "first test passing" in about an hour. You need some
Qiskit; you do not need to know Slurm or HPC yet. Text in double angle brackets that starts with FILL is waiting
for the maintainer to fill in.

## 1. What this project is

`hybrid-qc-patterns` is a catalog of tested, copy-adaptable patterns for running hybrid
quantum-classical workloads on Slurm-managed HPC systems. It also has a small helper library,
`hybrid_patterns`, that handles the plumbing (run directories, checkpoints, provenance,
retries). The project is part of the Qiskit Advocate Mentorship Program (QAMP 2026).

Besides code, the project has three deliverables:

- a **showcase demo** of the patterns,
- a **blog post**,
- a **Qiskit Ecosystem submission**.

Schedule:

| Milestone | Date |
|---|---|
| Kickoff | 23 Nov 2026 |
| Checkpoint 1 | 16 Dec 2026 (3-minute presentation by one mentee; the trial period ends here) |
| Checkpoint 2 | 18 Jan 2027 (short written report, 500 to 1,000 words) |
| Final showcase | End of February or beginning of March 2027 (date to be confirmed). The MVP deadline is 23 Feb 2027. |

## 2. People and channels

- **Mentor:** Dikran Meliksetian (GitHub: [@dmeliksetian](https://github.com/dmeliksetian))
- **Chat channel:** [the project channel on Discord](https://discord.com/channels/1275388429231984640/1571955824056733716)
- **Weekly call (60 minutes):** Mondays at 8:00 am Eastern Time (ET). Meeting link: [Zoom](https://unewhaven.zoom.us/j/95822662740?pwd=ZxeLcUutU9iuBYhHO5UQtnmaCkWlDn.1)
- **Program admins:** Radha Pyari Sandhir (GitHub: [@quantum-kittens](https://github.com/quantum-kittens))

## 3. Get access

1. Accept the repository invitation you received from GitHub (by email, or on the repository
   page).
2. Turn on two-factor authentication for your GitHub account (GitHub: Settings, then
   "Password and authentication").
3. You will have **Write** access. That lets you create branches in this repository and push to
   them. It does not let you push to `main`; `main` is protected and changes reach it only
   through a reviewed pull request that the maintainer merges.

## 4. Set up your machine

You need Python 3.10 or newer and `git`.

```bash
git clone <the repository URL: green "Code" button on the repository page>
cd hybrid-qc-patterns
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest
python examples/two_stage_chain/run_local.py --root /tmp/hybrid-runs
```

What you should see:

- `pip install` finishes without errors. The `dev` extra includes the tests, `ruff`, and the
  Aer simulator.
- `ruff check .` prints `All checks passed!`.
- `pytest` ends with a line like `53 passed, 4 deselected`. The deselected tests are the
  integration tests, which need the Slurm testbed.
- The last command prints `run dir: /tmp/hybrid-runs/<a timestamp>`. Open `result.json` in that
  folder: it should show `ghz_weight` near 1.0.

If a command fails, paste the full error in [the project channel on Discord](https://discord.com/channels/1275388429231984640/1571955824056733716).

**Optional: run `ruff` automatically before each commit.** The `dev` extra includes
[`pre-commit`](https://pre-commit.com/). To switch it on, run this once inside the repository:

```bash
pre-commit install
```

From then on, `git commit` runs `ruff check` first and stops if it finds a problem. Skip this if
you prefer to run `ruff check .` by hand; CI checks it either way.

## 5. Platforms

Use **Linux, macOS, or Windows with WSL2** (run all the commands above inside WSL2). Native
Windows is not supported.

## 6. Reading order (about 30 minutes)

1. [`README.md`](README.md): what the patterns are and how the repository is laid out.
2. [`docs/helpers.md`](docs/helpers.md): the helper library and the run directory idea that
   every pattern is built on.
3. [`examples/two_stage_chain/`](examples/two_stage_chain/): read the code. It is the smallest
   complete example: two stages chained with Slurm, also runnable locally.
4. [`docs/execution-classes.md`](docs/execution-classes.md): which examples may run on
   hardware and which stay on simulators, and why.
5. [`docs/pattern-01-design.md`](docs/pattern-01-design.md) and
   [`docs/pattern-02-design.md`](docs/pattern-02-design.md): the designs behind the first two
   patterns, and the work still open.

Keep these two open while you read:
[`docs/architecture.md`](docs/architecture.md), a picture of how the pieces fit together, and
[`docs/glossary.md`](docs/glossary.md), which defines the terms (QRMI, SQD, Open Plan, `afterok`
and so on) and links to the official Slurm documentation.

## 7. Your first task

Tasks are GitHub issues. The mentor assigns them; see the suggested order in
[`docs/seed-issues.md`](docs/seed-issues.md) (section "Dependencies and suggested split"). The
workflow, from claiming an issue to review, is in [`CONTRIBUTING.md`](CONTRIBUTING.md).

A task is **done** when the checklist in the pull request template is ticked: `ruff check .`
and `pytest` pass, tests cover the change, the docs match, and there are no secrets in the diff.

## 8. Credentials

Simulator work needs none. If your task needs IBM credentials, read the
[Credentials](#credentials) section below first.

## 9. Credit

Everyone on the project, the mentor and all mentees, is listed as an author in the blog post,
the final showcase and the Qiskit Ecosystem listing.

## 10. Code of conduct, and if something goes wrong

Read the [Code of Conduct](CODE_OF_CONDUCT.md). If something goes wrong, or you are unsure who
to ask, start with the mentor in the project channel. If it is about the mentor or the team,
or it is private, post in #qamp-support on the QAMP Discord and tag @Admin, or use /report to
ask for a private support ticket. Do not email or DM the admins.

## Credentials

**Simulator work needs no credentials.** Most tasks, and every unit test, run on a simulator.

**What you need.** Nothing, for most tasks: they run on a simulator.

Only a few tasks run on real IBM hardware through the Slurm testbed. For those, use your own
free IBM Quantum Platform account (Open Plan). **The mentor does not share API keys, and you
should never ask for or send one.** Create your key in your own account and keep it to
yourself. The patterns avoid sessions, so the Open Plan is enough.

Keep Open Plan usage limits in mind: use the simulator for development and keep hardware runs
short and few.

**Where to put a key.** Only in environment variables, or in the Slurm testbed's own
configuration (see [`docs/testing-on-the-testbed.md`](docs/testing-on-the-testbed.md)). Never in
the repository: not in code, not in a notebook, not in a config file you commit.

[`.env.example`](.env.example) lists the variable names the project uses, with no values. If you
want a local file, copy it to `.env` (git ignores `.env`), fill it in, and export the variables
in your shell. Never put a real value in `.env.example`; a test fails if you do.

**If you commit a key by mistake**, tell the mentor at once. The key must be revoked, because
anyone with access to the repository history can read it. Deleting the commit is not enough.
Do not paste keys in chat, issues, pull requests or logs either.
