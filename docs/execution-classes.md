# Execution classes: sessions, simulators and hardware

Some hybrid algorithms need a Qiskit Runtime **session** (typically iterative or variational
loops where each step depends on the previous result). IBM's docs state that Open Plan users
cannot submit session jobs, so those algorithms cannot run on Open Plan hardware. This does
not mean they are out of scope. It means they follow a stricter process.

## The two classes

| Class | Needs a session? | Where it may run | Open Plan hardware? |
|-------|------------------|------------------|---------------------|
| **hardware-eligible** | No | simulator, then hardware | Yes (job and batch mode; see "Verified") |
| **simulator-only** | Yes | simulator by default; hardware only on a plan that supports sessions, and never as a default or in tutorials | No |

Every pattern and example declares its class in its README ("Execution class" section).

## Process

1. Develop and test on a simulator (Aer or a fake backend). This applies to both classes.
2. Validate results on a simulator: unit tests and the simulator run must pass in CI.
3. Only **hardware-eligible** examples are then tried on real hardware (job or batch mode on
   Open Plan).
4. **Simulator-only** examples stay on simulators in CI, docs and the showcase. If a mentor or
   mentee has a plan that supports sessions, a hardware run may be added as an optional,
   clearly labelled extra. It is never required to pass.

## Rules for contributors

- Write algorithms against the primitives interface and take the execution target as a
  parameter (simulator primitive, or a runtime mode), so the same code runs on a simulator
  without creating a `Session` object. A simulator has no queue, so it needs none.
- Do not put a `Session` in the code path that runs by default or in CI.
- Mark any test that needs hardware or a session-capable plan with `@pytest.mark.integration`.
- Say plainly in the README of a simulator-only example why it needs a session.

## Verified

- IBM's execution-modes page states that Open Plan users cannot submit session jobs.
- Open Plan batch mode: the project maintainer tested it successfully on an Open Plan account,
  both inside the testbed cluster (through QRMI) and outside it (reported 2026-11-02).
  IBM's page does not say either way, so re-check if plan rules change.

## Open items (not yet verified)

- The exact helper API for swapping a simulator primitive for a session on capable plans.
  To be designed and tested; nothing here has been implemented.
