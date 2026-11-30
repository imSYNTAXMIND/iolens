# iolens

**iolens** — a lab for hexadecimal port I/O and MMIO captures: visual diff, a streaming predictor, and a terminal viewer. Drop two
captures, align them, color every record, then walk the differences one at
a time with the math and an LLM-ready explanation beside each step.

Open `index.html` directly in a browser — no server, no network, no
dependencies. The demo capture loads automatically.

![iolens demo](docs/demo.gif)

![iolens browser viewer](docs/screenshot.png)

## What it does

- parses hex I/O logs (`0.000 OUT 0x3f8 0x41`) or JSON captures
- aligns two streams with weighted Needleman–Wunsch, so an inserted byte
  becomes a gap instead of shifting the whole rest of the stream
- classifies every aligned record:

| color | kind | meaning |
|---|---|---|
| green | `same` | same op, address, width, value |
| amber | `value` | same op/address, different payload (XOR + bit count shown) |
| orange | `target` | same op/width, different address (retargeted access) |
| red | `onlyA` | present only in A (dropped) |
| blue | `onlyB` | present only in B (new) |

- computes Hamming distance over comparable operations, Levenshtein on the
  value sequences, per-capture entropy, change rate, address count
- steps one record at a time (`←` `→`, `space` plays) with a detail card
- writes a deterministic explanation for each step, and a full prompt you
  can paste into an LLM (`LLM prompt` copies the window ±3 steps plus stats)

## Quick start

```sh
./iolens view          # browser viewer + demo
./iolens tui           # terminal viewer + demo
./iolens tui --a demo/a.log --b demo/b.log

# or convert your own log and then drag the JSON files onto A / B
python3 iolens.py parse capture.log -o capture.json
python3 iolens.py diff a.json b.json --only-diff --step 3 --prompt
```

## Setup

The browser viewer is static: open `index.html`. The TUI and predictor need
Python packages:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python textual numpy scikit-learn
# optional CPU training
uv pip install --python .venv/bin/python torch --index-url https://download.pytorch.org/whl/cpu
```

`./iolens` uses `.venv/bin/python` when present and falls back to `python3`.
`./iolens test` runs the suite (Node + Python, no network).

Deep link to a step: `index.html?step=3`.

Read the [case study](docs/case-study.md) for a measured run on a 200k-event
capture.

The viewer also has **paste logs**: two textareas, same line format, no
files needed.

## Capture format

One record per line. Comments (`#`) and blank lines are ignored.

```
0.000 OUT 0x3f8 0x41
0.010 IN  0x3f8 0x00
0.400 MW  0xfee00000 0x00000020
0.430 MR  0xfee00030 0x00000001
```

- field 1: timestamp in seconds
- field 2: operation (`IN`/`OUT` for port I/O, `MR`/`MW` for MMIO; the
  last letter decides read vs write in the narration)
- field 3: address, lowercase `0x…`
- field 4: value; width is inferred from the digit count
  (`0x41` → 1 byte, `0x00000020` → 4 bytes)

JSON is either a bare array or `{ "name": "...", "records": [...] }` with
`{t, op, addr, width, value}` per record (`value` may be an int or hex
string).

## Algorithms

**Alignment** — Needleman–Wunsch with scores: identical key and value `+4`,
same key different value `+2`, different key `-4`, gap `-1`. The asymmetry
is deliberate: a different key must be cheaper as two gaps than as a
mismatch, otherwise one inserted byte shifts every following value.

**Classification** — key is `op|addr|width`. Matched pairs are `same` or
`value`; an adjacent delete+insert with the same op and width is merged
into `target` (retarget), so an address change reads as one event rather
than two.

**Math panel** — Hamming bits over matched same-key pairs, Levenshtein
over the value sequences, Shannon entropy of the value distribution per
capture, change rate, distinct addresses.

## Capture sources (and the privileged line)

This tool analyzes captures; it does not tap hardware itself.

| source | privilege |
|---|---|
| emulator trace (QEMU `-trace`, Bochs, Unicorn hooks) | none, emitted by the emulator |
| static/hand-written log, test vector | none |
| `perf`/`bpftrace` tracepoints | root or `CAP_PERFMON`/`CAP_BPF` |
| `/dev/mem`, `ioperm`/`iopl`, real port I/O | root or `CAP_SYS_RAWIO` |
| hardware debugger (SWD/JTAG, logic analyzer) | physical access |

So the viewer is unprivileged by design; producing a *real* port I/O or
MMIO stream from this machine requires root, a hypervisor, or hardware.
That matches the earlier split: seccomp/Landlock can guard your own
process tree without root, but observing the machine from outside cannot.

## Cortex: predictor + verifier for multi-hour captures

`cortex.py` is the deterministic half of the “AI finds it faster” loop.
The rule is **compress, don't paste**: a 5-hour capture never goes into a
context window.

| capture rate | events in 5 h | text | tokens (~8/event) | scan here |
|---|---|---|---|---|
| 100 ev/s | 1.8 M | ~45 MB | ~14 M | ~20 s |
| 1 k ev/s | 18 M | ~450 MB | ~144 M | ~3 min |
| 10 k ev/s | 180 M | ~4.5 GB | ~1.4 B | ~30 min, chunked |

Even the smallest row is 14× a 1 M-token window, and attention cost grows
quadratically — so raw capture is not the input.

Pipeline:

1. **Symbolize** — `op:addr`, optional value.
2. **Predict** — smoothed n-gram next-event model; per-event surprisal
   `-log2 p(event | last k symbols)`.
3. **Rank windows** with four independent features: max surprisal (first
   sighting), p95 (sustained), novelty (never-seen symbol), KL divergence
   of the window's symbol distribution from the global one. Overlapping
   windows are suppressed, so one burst produces one candidate.
4. **Retrieve** the top-k windows into a bounded prompt (`--prompt`).
5. **Verify** — the LLM's claims are checked against the capture:
   address exists, count matches, periodicity replays, A/B diff agrees.
   The existing `iolens diff` is already a deterministic verifier.
6. **Optimize** — `--optimize` selects n-gram order on a *time* holdout
   (last 10%, no leakage). Once you have labels, the same hook can run
   Bayesian optimization over order/window/threshold to maximize
   precision@k.

Measured on this machine (i7-1165G7, no GPU use): 200 601 events
(2 000 s, 4.9 MB) scanned *and* four-order model selection in **1.9 s**,
≈105 k events/s. The injected anomaly (400 writes to a new address
`0x2F8`) lands in the top three windows; the cold-start window is
excluded by `--warmup`.

```sh
python3 cortex.py gen long.log --events 200000 --anomaly-at 0.62
python3 cortex.py scan long.log --top 5 --optimize --prompt report.txt
```

### Predictor vs verifier, and what not to do here

- **Predictor**: n-gram now; a small transformer (≤10 M params) is the
  next step if the data warrants it. It gives calibrated per-event
  surprisal, which is what ranking needs.
- **Verifier**: replay + conformal threshold (pick the cutoff so a clean
  holdout has ≤α false positives) + A/B alignment. An LLM alone is a
  poor verifier: it has no counts and will hallucinate periodicity.
- **Not here**: feeding 5 h to a base model, or fine-tuning on 144 M
  tokens on a 2 GB MX350. That GPU can host a 1–3 B 4-bit model for
  narration, not training. Rent a GPU or train the small predictor
  locally instead.
- **Policy**: the LLM proposes, the deterministic layer disposes. Every
  claim carries a timestamp/window id the verifier can check.

## Terminal UI

`./iolens tui` opens the same alignment in a Textual TUI: black panel,
light-red readout, per-row glyphs (`= ≠ → − +`), a red delta sparkline,
and the math/explanation beside the table.

| key | action |
|---|---|
| `←` `→` | step one record |
| `space` | play / pause |
| `d` | only differences |
| `g` / `G` | first / last |
| `q` | quit |

![Terminal UI](docs/tui.png)

The TUI imports the same `iolens.py` analyzer, so alignment and statistics
cannot drift between the browser and the terminal. Rust + ratatui is the
port target if this becomes an installed ops binary; Python + Textual
wins while the algorithms are still moving.

## Files

| path | role |
|---|---|
| `index.html` | viewer shell |
| `app.js` | parser, alignment, math, narration, UI (also `require()`-able in Node) |
| `demo.js` | embedded demo capture |
| `style.css` | black / light-red theme, DSEG fonts |
| `fonts/` | DSEG7 + DSEG14 (SIL OFL 1.1) |
| `iolens_tui.py` | Textual terminal UI |
| `iolens` | launcher: `view`, `tui`, `diff`, `parse`, `scan`, `train`, `test` |
| `iolens.py` | CLI: `parse` logs, `diff` captures, `--prompt` |
| `cortex.py` | n-gram predictor, window ranker, model optimizer, LLM prompt |
| `train_seq.py` | tiny transformer trainer (CPU smoke / Colab GPU) |
| `kaggle_ngids.py` | Kaggle download + streaming convert to NumPy |
| `ngids_probe.py` | AUC / precision@k against the dataset labels |
| `colab/train_ngids.ipynb` | Colab notebook with a validation gate |
| `demo/a.log`, `demo/b.log` | demo inputs |
| `tests/run.sh` | JS/Python parity checks |

## Tests

```sh
./tests/run.sh
```

Checks JS syntax, the expected 6 differences on the demo, and that the
Python CLI computes the same counts as the browser code.
