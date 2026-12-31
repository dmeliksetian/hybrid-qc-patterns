# Design: Pattern 3, Sample syndromes, decode at scale

Status: **proposed, nothing implemented.** Stretch candidate, suggested for a mentee interested
in quantum error correction (QEC). Every item marked **Open** is undecided.

## Goal
Show the workflow "produce many QEC syndrome shots, decode them in parallel with a classical
decoder, and merge the results into logical error rates". It combines Pattern 1 (sample, then
post-process) with Pattern 2 (fan-out): the decode step is embarrassingly parallel, so a Slurm
array splits the shots into chunks. It is **offline decoding only**: decoding that must keep
pace with the hardware in real time is a latency problem that Slurm does not address, and the
pattern makes no claim about it.

## Execution class
Simulator first. The syndrome source can be a simulator (no session, no QPU). A hardware source
for a repetition code uses dynamic circuits with mid-circuit measurement; whether that runs in
job mode on the Open Plan, and through qrmi's `ExecutorSampler`, is **not verified**. Until it is,
the pattern is `simulator-only` for the sampling step and hardware is an optional extra. See
[execution-classes.md](execution-classes.md).

## Workflow

```mermaid
flowchart LR
    gen["generate<br/>(syndromes -> shots/{i}.npz)"]
    cal["calibrate<br/>(spin correlations -> calib.npz)"]
    dec["decode (Slurm array)<br/>(each writes out/{i}.json)"]
    col["collect<br/>(checks all chunks, LER -> summary.json)"]

    gen -- afterok --> cal
    cal -- afterok --> dec
    dec -- afterany --> col
```

1. **generate** (one job, or an array over code distances): produce syndrome shots for a code
   (a repetition code to start) at one or more distances and noise levels, and write them in
   chunks of a fixed number of shots to the run directory. The source is a simulator by default
   (a stabilizer-circuit simulator is the natural candidate), or counts from a hardware run.
2. **decode** (array): task `i` reads chunk `i`, runs the decoder, and writes the number of
   shots decoded, the number of logical failures, and the decoder settings to `out/<i>.json`.
   Tasks never write the manifest; each writes its own `tasks/decode/<i>.json`, as in Pattern 2.
3. **collect**: runs after the array whatever its exit codes (`afterany`), calls
   `RunDir.summarize` to check every chunk, then merges the counts per (distance, noise, decoder)
   into logical error rates with their statistical uncertainty, and writes `result.json`.

Chunking is the Pattern 2 mapping rule: task `i` takes chunk `i` of a `chunks.json` written by
generate, and `NUM_TASKS` is the number of chunks.

## What the example can show
- Logical error rate against code distance, showing whether the error rate falls as the distance
  grows (below threshold) or not.
- A decoder comparison on identical syndromes, as separate decode arrays. As a stretch, hard
  decoding against decoding that uses the analog "soft" measurement information, in the spirit of
  Hanisch, Hetenyi and Wootton, *Soft information decoding with superconducting qubits*
  (arXiv:2411.16228), which reports that soft decoding raised the threshold by about 25 percent on
  IBM repetition-code experiments. The example should aim to reproduce the comparison in miniature,
  not the paper's results.
- Strong scaling of the decode step: the same shots decoded with 1, 2, 4 and 8 tasks, with the
  timing recorded.

## Run directory contract
```
<root>/<run_id>/
  manifest.json                     schema version, run_id, stage statuses (generate, decode, collect)
  provenance.json                   stage provenance; tasks merged from completed decode tasks
  chunks.json                       chunk id, distance, noise level, shots, seed, decoder
  shots/<i>.npz                     syndrome data for chunk i (format Open)
  tasks/decode/<i>.json             per-task status, written only by task i
  tasks/decode/<i>.provenance.json  per-task provenance, written only by task i
  out/<i>.json                      per-chunk counts and decoder settings
  result.json                       logical error rates with uncertainties
  logs/
```
All writes are atomic. Each chunk's seed is recorded, so a re-run of one chunk is reproducible.

## Library surface (`hybrid_patterns`)
- Existing: `RunDir.create`, `RunDir.stage(name, task=i)`, `RunDir.summarize`,
  `provenance.record_stage`, `provenance.record_task_provenance`,
  `checkpoint.atomic_write_json`, `read_json`.
- **Provenance.** Each chunk should record the decoder name and version, its settings, the code
  and noise parameters, and the seed. Parallel Slurm array tasks must not call
  `provenance.record_stage` on the shared `provenance.json`; instead, each decode task `<i>`
  calls `provenance.record_task_provenance(run.provenance_path, "decode", i, ...)` to write an
  isolated `tasks/decode/<i>.provenance.json` file (clearing any prior file on retry, and
  recording `status="failed"` with `error_message=type(exc).__name__` on failure). In the
  collect stage, `RunDir.summarize` merges available provenance for expected completed (`done`)
  tasks into `provenance["decode"]["tasks"]`, leaving failed-task records in their per-task
  files (see [pattern-02-design.md](pattern-02-design.md) and [helpers.md](helpers.md)).
- **Open: Retries.** Not used for the simulator syndrome source (`AerSimulator`), which is local
  and deterministic (failures should fail fast). `retry.with_backoff` wraps QPU job submission
  and polling only on the optional real-hardware path.

## Backend selection
`HYBRID_BACKEND`, a local simulator by default, credentials from the environment only (the same
convention as Pattern 1).

## Failure handling
Same as Pattern 2: a failed or killed decode task is recorded in its own file, collect still runs
(`afterany`), marks `decode` failed with the chunk ids that are not done, and exits non-zero; one
chunk is re-run by resubmitting its task and then collect.

## Testing
- Unit (CI, simulator only): chunking is deterministic from the seed; decoding a tiny chunk gives
  the expected failures; merging counts into rates and uncertainties; a missing chunk makes collect
  fail; an unprotected qubit has a higher logical error rate than the code at low noise.
- Integration (`@pytest.mark.integration`): the full chain on the testbed with a simulator source.
  A hardware run is optional and never required to pass.

## Open
- **Decoder.**
  - *Candidates*
  
  | Library | Version |
  |---|---|
  | beliefmatching    | 0.2.0 |
  | fusion_blossom    | 0.2.13 |
  | ldpc              | 2.4.1 |
  | mwpf              | 0.2.12 |
  | PyMatching        | 2.4.0 |
  | stimbposd         | 0.2.0 |
  | tesseract_decoder | 0.1.1 |

  ![Decoder Speed vs. Accuracy Pareto Plot](pareto.svg)

  - *Criteria*: dynamic reweighting > accuracy > speed
  
  | Decoder | Installs in CI | License | Throughput | Latency | LER | Dynamic reweighting |
  |---|---|---|---|---|---|---|
  | pymatching             | pymatching 2.4.0 | Apache-2.0 |   275,259 shots/s |    3.63 us/shot | LER=0.0029 | per shot |
  | fusion_blossom         | fusion-blossom 0.2.13 | MIT |     9,734 shots/s |  102.74 us/shot | LER=0.0027 | `dynamic_weights` |
  | BpLsdDecoder    | ldpc 2.4.1 | MIT |     9,307 shots/s |  107.44 us/shot | LER=0.0030 | `update_channel_probs` |

  - *Top candidate*: `BpLsdDecoder` - BP(minsum)+LSD with `update_channel_probs` for continuous soft-LLR decoding.
  - *Runner up*: `fusion_blossom` - exact MWPM with `dynamic_weights` for integer-scaled soft-LLR decoding.
  - *Reproducibility*
    ```
    git clone https://github.com/marcosj/QECathlon
    cd QECathlon
    python -m venv .venv
    source .venv/bin/activate
    pip install -e ".[all]"
    python -m qecathlon --code repetition
    python -m qecathlon --code repetition --aer -d 7 --p 0.01 --shots 32000
    ls results
    ```

- **Syndrome source and format.**
  - **Simulator**: AerSimulator(method="stabilizer") with SI1000 noise and deterministic per-chunk seeds
    - **Expected Input**: `distance=3..7`, `rounds=4`, `noise_level=0.005`, `shots=5000`, `seed=42`
  - **Output format**: compressed .npz chunks.
    - **Schema**: detectors, observables, final_data, soft_llrs (optional).
    - **Chunk size:** `5,000` shots/chunk (10 chunks for `50,000` shots total; a few MB per chunk on disk/RAM).
- **Empirical priors**
  - The `calibrate` stage estimates edge priors empirically from detector spin correlations (no analytical DEM needed). The estimator assumes independent, graph-like (weight $\le 2$) errors.
  - For the simulator, it recovers the exact error probabilities. On a real QPU, leakage and crosstalk break these assumptions, though it still provides useful effective priors for decoding.
  - *Reproducibility*
    ```bash
    git clone https://github.com/marcosj/qpu_priors
    cd qpu_priors
    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    python priors.py
    ```

- **Hardware path (unverified; optional extra)**
  - Dynamic repetition-code circuits (`measure` + `reset`) are supported in **Job** and **Batch** mode on Open Plan Heron and fake backends, using the `Executor` primitive with a custom program.
  - *Reproducibility*
    ```bash
    git clone https://github.com/marcosj/iq2llr
    cd iq2llr
    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    python qpu.py -d 5 -r 4 --shots 16 -o data/rep_d5_r4.npz
    python viz.py data/rep_d5_r4.npz
    ```

  - `Executor` has not yet been verified on the testbed with `--qrmi` (deferred to #24); hardware remains optional.

- **Scope.** Repetition code only at first; surface code, up to distance 5, can be added later.

## Out of scope
Real-time or low-latency decoding, full surface-code experiments, sessions, and claims about
decoder speed or accuracy beyond what the example measures.
