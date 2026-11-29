<p align="center">
  <img src="assets/logo.png" alt="inputseal logo" width="160">
</p>

<h1 align="center">inputseal</h1>

<p align="center">
  <strong>Was this game session played by a human, or a script?</strong><br>
  Deterministic input-timing statistics — interval entropy, regularity,<br>
  periodicity and burst analysis — with a documented, reproducible verdict.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-stdlib%20only-blue" alt="stdlib only">
  <img src="https://img.shields.io/badge/dependencies-0-brightgreen" alt="zero dependencies">
  <img src="https://img.shields.io/badge/LLM-not%20required-brightgreen" alt="no LLM">
  <img src="https://img.shields.io/badge/API%20key-none-brightgreen" alt="no API key">
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache-2.0">
  <img src="https://img.shields.io/badge/version-1.0.0-orange" alt="v1.0.0">
  <img src="https://img.shields.io/badge/selftest-29%2F29%20passing-brightgreen" alt="selftest">
</p>

---

## What is inputseal?

Play-to-earn games and competitions ban bots, but a ban needs more
than a suspicion. inputseal analyzes the one thing every session
produces and every script struggles to fake well: **the timing of
its inputs**.

Humans are irregular in characteristic ways — pauses to think,
bursts of fast actions, a rhythm that drifts. Simple bots are
regular in characteristic ways — the same interval hundreds of
times, a short loop repeated forever, not one fast input in a
ten-minute session. inputseal computes a battery of deterministic
statistics over the gaps between inputs, scores them against
documented thresholds, and issues a verdict: **HUMAN-LIKE**,
**SUSPICIOUS**, or **BOT-LIKE**. Same log in, same verdict out —
no LLM, no model, no network.

## Input format

JSONL — one input event per line, each a JSON object with a numeric
millisecond timestamp under the key `t` (or `ts`):

```jsonl
{"t": 1000.0, "type": "keydown", "key": "space"}
{"t": 1312.5, "type": "keydown", "key": "space"}
{"t": 1590.1, "type": "click", "button": "left"}
```

The timestamp is the only field read; everything else is ignored.
Events are sorted by timestamp before analysis (the file does not
need to be in order), duplicate timestamps are allowed, and blank
lines are skipped. A line that is not valid JSON, or an event with
no numeric `t`/`ts`, is an error (exit 2, naming the line). Fewer
than 50 events cannot support a verdict: **INSUFFICIENT**, exit 2.

## Metrics

All metrics are computed on the inter-input intervals (ms):

| Metric | What it measures |
|---|---|
| count / duration / inputs per minute | session size and pace |
| interval mean, median, stdev | the basic shape of the rhythm |
| **CV** (stdev / mean) | relative spread — metronome bots sit near 0 |
| **interval entropy** | Shannon entropy of intervals binned at 10 ms, in bits, plus a 0..1 normalized view (H ÷ log₂ of the bins spanning the observed range) |
| **mode share** | fraction of intervals equal (rounded to the nearest 5 ms) to the single most common interval |
| **exact-repeat ratio** | fraction of intervals exactly equal to the previous interval |
| **burst ratio** | fraction of intervals under 30 ms |
| **autocorrelation** | lag-1, and the strongest absolute value over lags 1..16 — a repeating bot loop lights up at its period lag |
| **regular-window share** | fraction of consecutive 50-interval windows whose CV is under 0.08 — catches a bot segment hiding inside a human session |

## Scoring and verdicts

Each metric earns documented BOT or HUMAN points:

| Metric | BOT points | HUMAN points |
|---|---|---|
| CV | < 0.08 → 3 · < 0.15 → 2 · < 0.22 → 1 | ≥ 0.35 → 2 · ≥ 0.25 → 1 |
| entropy (bits) | < 1.5 → 3 · < 3.6 → 2 · < 4.2 → 1 | ≥ 5.0 → 2 · ≥ 4.6 → 1 |
| mode share | ≥ 0.50 → 4 · ≥ 0.28 → 3 · ≥ 0.18 → 2 · ≥ 0.12 → 1 | ≤ 0.12 → 1 |
| exact-repeat | ≥ 0.25 → 2 · ≥ 0.10 → 1 | ≤ 0.03 → 1 |
| autocorr max | ≥ 0.70 → 3 · ≥ 0.45 → 2 · ≥ 0.30 → 1 | ≤ 0.20 → 1 |
| regular windows | ≥ 0.50 → 3 · ≥ 0.20 → 2 · ≥ 0.10 → 1 | — |
| burst ratio | exactly 0 over ≥ 200 intervals → 1 | 0.01–0.25 → 1 |

| Verdict | Rule | Exit |
|---|---|---|
| **HUMAN-LIKE** | otherwise | 0 |
| **SUSPICIOUS** | bot ≥ 3, or bot − human ≥ 2 | 1 |
| **BOT-LIKE** | bot ≥ 7 **and** bot − human ≥ 4 | 1 |
| **INSUFFICIENT** | fewer than 50 events | 2 |

The thresholds are tuned on the synthetic fixtures in
`selftest.py` — a gaussian human with pauses and bursts, a
±2 ms metronome, a 5-interval loop bot, and a 70/30 human/bot
hybrid — and classify all of them with margin (the fixtures were
additionally swept across 40 random seeds each during development
with zero misclassifications).

## Quickstart

No installation, no dependencies — just Python 3.10+:

```bash
git clone https://github.com/jawaadalah/inputseal
cd inputseal
python3 inputseal.py selftest        # 29/29 checks, runs in seconds
python3 inputseal.py analyze session.jsonl
python3 inputseal.py analyze session.jsonl --json
```

Or install the `inputseal` command with pip:

```bash
pip install git+https://github.com/jawaadalah/inputseal
inputseal analyze session.jsonl
```

The full selftest suite runs from a repo checkout — after cloning,
run `python3 selftest.py`.

## Demo (real output)

A human-like session (synthetic: clamped gaussian around 260 ms
with pauses and bursts, 651 events):

```text
$ python3 inputseal.py analyze demo-human.jsonl
inputseal 1.0.0 - analyze
  file:      demo-human.jsonl
  events:    651 (duration 3.3 min, 195.7 inputs/min)
  intervals: mean 307.1 ms  median 253.7 ms  stdev 342.5 ms  CV 1.115
  entropy:   5.60 bits (normalized 0.66)
  mode share: 0.025   exact-repeat: 0.000   burst (<30 ms): 0.012
  autocorr:  lag-1 -0.013   max(lag 1..16) 0.132
  windows:   13 windows of 50 intervals, regular share 0.000
  score:     bot 0  human 8
  verdict:   HUMAN-LIKE
```

A metronome bot (fixed 250 ms ± 2 ms jitter, 601 events) — every
regularity signal fires at once:

```text
$ python3 inputseal.py analyze demo-metronome.jsonl
inputseal 1.0.0 - analyze
  file:      demo-metronome.jsonl
  events:    601 (duration 2.5 min, 240.5 inputs/min)
  intervals: mean 249.9 ms  median 249.9 ms  stdev 1.2 ms  CV 0.005
  entropy:   1.00 bits (normalized 0.21)
  mode share: 1.000   exact-repeat: 0.000   burst (<30 ms): 0.000
  autocorr:  lag-1 0.091   max(lag 1..16) 0.091
  windows:   12 windows of 50 intervals, regular share 1.000
  score:     bot 14  human 2
  verdict:   BOT-LIKE
```

(Paths trimmed for display; all numbers are the real ones from
these runs. The selftest also covers a repeating-loop bot —
autocorrelation 1.000 at its period lag — and a 70 % human /
30 % metronome hybrid, which lands on SUSPICIOUS.)

## Honest limits

- **Heuristics, not proof of humanity.** inputseal measures how
  *regular* a session's timing is. It cannot prove who or what
  produced the inputs, and a HUMAN-LIKE verdict is not an identity
  guarantee — treat the verdict as one documented signal in a
  larger review, never as sole grounds for a ban.
- **A humanized bot can pass.** A script that draws its delays from
  a human-like distribution — with pauses, bursts and drift — is
  timing-indistinguishable from a human by these metrics. inputseal
  catches metronomes, loops and lazy randomizers, not careful
  mimicry.
- **Some humans look bot-like.** Legitimate macro use, accessibility
  input tools, turbo controllers, and rhythm-game play (where the
  *game* dictates near-metronome timing) can all produce regular
  intervals. SUSPICIOUS means "worth a human look", nothing more.
- **Timing only.** The log's content — what was pressed, where the
  pointer was, what happened in the game — is never analyzed, and
  no identity or device data is involved.
- **Thresholds are tuned on synthetic fixtures**, not on clinical
  or production data. They are documented above precisely so you
  can judge — and adjust — them for your game's pace before relying
  on them; a slow turn-based game and a fighting game have very
  different human rhythms.
- **Short sessions say nothing.** Below 50 events the tool refuses
  to guess (INSUFFICIENT, exit 2) rather than dress up a coin flip
  as a verdict.

## License

Apache-2.0 — see [LICENSE](LICENSE).
