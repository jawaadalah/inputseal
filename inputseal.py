#!/usr/bin/env python3
"""inputseal - was this game session played by a human, or a script?

Play-to-earn games and competitions need to know whether a session
was played by a person or by a bot. inputseal answers with timing
alone: it reads a JSONL log of input events, computes a battery of
deterministic statistics over the inter-input intervals, and scores
them against documented thresholds.

Humans are irregular in characteristic ways - pauses, bursts, drifting
rhythm. Simple bots are regular in characteristic ways - metronome
intervals, repeating loops, zero bursts over hundreds of inputs. The
metrics below measure exactly those signatures:

  * coefficient of variation (CV) of the intervals
  * Shannon entropy of the intervals, binned at 10 ms
  * mode share - how dominant the single most common interval is
  * exact-repeat ratio - intervals identical to the previous one
  * burst ratio - fraction of intervals under 30 ms
  * lag-1..16 autocorrelation of the interval series (periodicity)
  * regular-window share - fraction of 50-interval windows whose CV
    is under 0.08 (catches a bot segment inside a human session)

Each metric contributes documented BOT or HUMAN points; the verdict
is HUMAN-LIKE (exit 0), SUSPICIOUS (exit 1) or BOT-LIKE (exit 1).
Fewer than 50 events cannot support a verdict: INSUFFICIENT (exit 2).

This is a heuristic signal, not proof of humanity - see the README's
"Honest limits". A bot with humanized random delays can pass, and a
human using macros or playing a rhythm game can look bot-like.

Input format: JSONL, one input event per line, each an object with a
numeric millisecond timestamp under key "t" or "ts". All other fields
are ignored (but counted as part of the event). Events are sorted by
timestamp before analysis; duplicate timestamps are allowed.

Pure standard library. No LLM, no API key, fully deterministic: the
same file always produces the same metrics and the same verdict.
"""

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
from collections import Counter

VERSION = "1.0.0"

MIN_EVENTS = 50          # below this, no verdict is issued
BIN_MS = 10              # entropy bin width
MODE_ROUND_MS = 5        # mode share rounds intervals to nearest 5 ms
BURST_MS = 30            # intervals below this count as bursts
MAX_LAG = 16             # autocorrelation lags 1..MAX_LAG
WINDOW = 50              # regular-window size, in intervals
WINDOW_CV = 0.08         # a window with CV below this is "regular"


class UsageError(Exception):
    """A usage or input error (exit 2)."""


# ------------------------------------------------------------------ input

def load_events(path):
    """Read a JSONL input log, return the sorted timestamp list."""
    try:
        fh = open(path, "r", encoding="utf-8")
    except OSError as exc:
        raise UsageError("cannot read %s: %s" % (path, exc.strerror or exc))
    events = []
    with fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                raise UsageError("line %d: invalid JSON" % lineno)
            if not isinstance(obj, dict):
                raise UsageError("line %d: not a JSON object" % lineno)
            t = obj.get("t", obj.get("ts"))
            if isinstance(t, bool) or not isinstance(t, (int, float)):
                raise UsageError(
                    "line %d: missing numeric 't'/'ts' timestamp" % lineno)
            events.append(float(t))
    events.sort()
    return events


# ---------------------------------------------------------------- metrics

def _pearson(xs, ys):
    """Pearson correlation, 0.0 when either side has zero variance."""
    n = len(xs)
    if n < 2:
        return 0.0
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0.0 or syy == 0.0:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)


def compute_metrics(events):
    """All timing metrics over the inter-input intervals, in ms."""
    n = len(events)
    intervals = [b - a for a, b in zip(events, events[1:])]
    m = len(intervals)
    duration = events[-1] - events[0] if n else 0.0

    mean = statistics.fmean(intervals)
    median = statistics.median(intervals)
    stdev = statistics.pstdev(intervals) if m > 1 else 0.0
    cv = (stdev / mean) if mean > 0 else 0.0

    # Shannon entropy of the intervals binned at BIN_MS, in bits, plus
    # a 0..1 view: H divided by log2 of the number of bins spanning
    # the observed range [0, max interval] - the maximum entropy this
    # session's range could have produced.
    counts = Counter(int(iv // BIN_MS) for iv in intervals)
    entropy = 0.0
    for c in counts.values():
        p = c / m
        entropy -= p * math.log2(p)
    total_bins = int(max(intervals) // BIN_MS) + 1 if intervals else 1
    norm_entropy = (entropy / math.log2(total_bins)) if total_bins > 1 else 0.0

    # Mode share: intervals rounded to the nearest MODE_ROUND_MS; the
    # fraction carried by the single most common rounded value.
    rounded = Counter(int(round(iv / MODE_ROUND_MS)) * MODE_ROUND_MS
                      for iv in intervals)
    mode_share = (max(rounded.values()) / m) if rounded else 0.0

    # Exact-repeat ratio: intervals exactly equal to the previous one.
    if m > 1:
        exact_repeat = sum(
            1 for i in range(1, m) if intervals[i] == intervals[i - 1]
        ) / (m - 1)
    else:
        exact_repeat = 0.0

    burst_ratio = sum(1 for iv in intervals if iv < BURST_MS) / m

    # Autocorrelation of the interval series: lag-1 on its own, and
    # the strongest absolute value over lags 1..MAX_LAG (a repeating
    # bot loop shows up at its period lag even when lag-1 is flat).
    autocorr_lag1 = _pearson(intervals[:-1], intervals[1:])
    autocorr_max = 0.0
    for lag in range(1, MAX_LAG + 1):
        if m - lag >= 8:
            r = abs(_pearson(intervals[:-lag], intervals[lag:]))
            if r > autocorr_max:
                autocorr_max = r

    # Regular windows: consecutive non-overlapping windows of WINDOW
    # intervals; a window is regular when its CV is under WINDOW_CV.
    n_windows = m // WINDOW
    regular = 0
    for w in range(n_windows):
        seg = intervals[w * WINDOW:(w + 1) * WINDOW]
        seg_mean = statistics.fmean(seg)
        seg_cv = (statistics.pstdev(seg) / seg_mean) if seg_mean > 0 else 0.0
        if seg_cv < WINDOW_CV:
            regular += 1
    regular_window_share = (regular / n_windows) if n_windows else 0.0

    return {
        "events": n,
        "intervals": m,
        "duration_ms": duration,
        "inputs_per_minute": (n / (duration / 60000.0)) if duration > 0 else 0.0,
        "interval_mean_ms": mean,
        "interval_median_ms": median,
        "interval_stdev_ms": stdev,
        "cv": cv,
        "entropy_bits": entropy,
        "entropy_normalized": norm_entropy,
        "mode_share": mode_share,
        "exact_repeat_ratio": exact_repeat,
        "burst_ratio": burst_ratio,
        "autocorr_lag1": autocorr_lag1,
        "autocorr_max": autocorr_max,
        "windows": n_windows,
        "regular_window_share": regular_window_share,
    }


# ---------------------------------------------------------------- scoring
# Documented points system. Each metric is compared against fixed
# thresholds; crossing a bot-like threshold earns BOT points, sitting
# in a human-like range earns HUMAN points. The verdict:
#   BOT-LIKE   bot >= 7 and bot - human >= 4
#   SUSPICIOUS bot >= 3 or bot - human >= 2 (but not BOT-LIKE)
#   HUMAN-LIKE otherwise
# Thresholds are tuned on the synthetic fixtures in selftest.py with
# wide margins - see the README table.

def score(metrics):
    """Return (bot_points, human_points, signals) for one metrics dict."""
    signals = []

    def sig(name, bot, human, detail):
        signals.append({"metric": name, "bot": bot, "human": human,
                        "detail": detail})
        return bot, human

    bot = human = 0

    cv = metrics["cv"]
    b, h = sig("cv",
               3 if cv < 0.08 else 2 if cv < 0.15 else 1 if cv < 0.22 else 0,
               2 if cv >= 0.35 else 1 if cv >= 0.25 else 0,
               "cv=%.3f" % cv)
    bot += b; human += h

    ent = metrics["entropy_bits"]
    b, h = sig("entropy_bits",
               3 if ent < 1.5 else 2 if ent < 3.6 else 1 if ent < 4.2 else 0,
               2 if ent >= 5.0 else 1 if ent >= 4.6 else 0,
               "entropy=%.2f bits" % ent)
    bot += b; human += h

    mode = metrics["mode_share"]
    b, h = sig("mode_share",
               4 if mode >= 0.50 else 3 if mode >= 0.28 else
               2 if mode >= 0.18 else 1 if mode >= 0.12 else 0,
               1 if mode <= 0.12 else 0,
               "mode_share=%.3f" % mode)
    bot += b; human += h

    rep = metrics["exact_repeat_ratio"]
    b, h = sig("exact_repeat_ratio",
               2 if rep >= 0.25 else 1 if rep >= 0.10 else 0,
               1 if rep <= 0.03 else 0,
               "exact_repeat=%.3f" % rep)
    bot += b; human += h

    ac = metrics["autocorr_max"]
    b, h = sig("autocorr_max",
               3 if ac >= 0.70 else 2 if ac >= 0.45 else 1 if ac >= 0.30 else 0,
               1 if ac <= 0.20 else 0,
               "autocorr_max=%.3f" % ac)
    bot += b; human += h

    rw = metrics["regular_window_share"]
    b, h = sig("regular_window_share",
               3 if rw >= 0.50 else 2 if rw >= 0.20 else 1 if rw >= 0.10 else 0,
               0,
               "regular_windows=%.3f" % rw)
    bot += b; human += h

    burst = metrics["burst_ratio"]
    b, h = sig("burst_ratio",
               1 if (burst == 0.0 and metrics["intervals"] >= 200) else 0,
               1 if 0.01 <= burst <= 0.25 else 0,
               "burst_ratio=%.3f" % burst)
    bot += b; human += h

    return bot, human, signals


def verdict_for(bot, human):
    if bot >= 7 and bot - human >= 4:
        return "BOT-LIKE", 1
    if bot >= 3 or bot - human >= 2:
        return "SUSPICIOUS", 1
    return "HUMAN-LIKE", 0


# ----------------------------------------------------------------- report

def _rounded(metrics):
    out = {}
    for key, val in metrics.items():
        out[key] = round(val, 6) if isinstance(val, float) else val
    return out


def analyze(path):
    """Full analysis of one log file -> (report dict, exit code)."""
    events = load_events(path)
    if len(events) < MIN_EVENTS:
        report = {
            "tool": "inputseal",
            "version": VERSION,
            "file": path,
            "verdict": "INSUFFICIENT",
            "events": len(events),
            "min_events": MIN_EVENTS,
            "error": "only %d events; at least %d are required "
                     "for a verdict" % (len(events), MIN_EVENTS),
        }
        return report, 2
    metrics = compute_metrics(events)
    bot, human, signals = score(metrics)
    verdict, code = verdict_for(bot, human)
    report = {
        "tool": "inputseal",
        "version": VERSION,
        "file": path,
        "verdict": verdict,
        "metrics": _rounded(metrics),
        "scores": {"bot": bot, "human": human},
        "signals": signals,
    }
    return report, code


def print_human(report):
    print("inputseal %s - analyze" % VERSION)
    print("  file:      %s" % report["file"])
    if report["verdict"] == "INSUFFICIENT":
        print("  events:    %d (minimum %d)"
              % (report["events"], report["min_events"]))
        print("  verdict:   INSUFFICIENT - %s" % report["error"])
        return
    m = report["metrics"]
    print("  events:    %d (duration %.1f min, %.1f inputs/min)"
          % (m["events"], m["duration_ms"] / 60000.0,
             m["inputs_per_minute"]))
    print("  intervals: mean %.1f ms  median %.1f ms  stdev %.1f ms  "
          "CV %.3f" % (m["interval_mean_ms"], m["interval_median_ms"],
                       m["interval_stdev_ms"], m["cv"]))
    print("  entropy:   %.2f bits (normalized %.2f)"
          % (m["entropy_bits"], m["entropy_normalized"]))
    print("  mode share: %.3f   exact-repeat: %.3f   burst (<30 ms): %.3f"
          % (m["mode_share"], m["exact_repeat_ratio"], m["burst_ratio"]))
    print("  autocorr:  lag-1 %.3f   max(lag 1..%d) %.3f"
          % (m["autocorr_lag1"], MAX_LAG, m["autocorr_max"]))
    print("  windows:   %d windows of %d intervals, regular share %.3f"
          % (m["windows"], WINDOW, m["regular_window_share"]))
    print("  score:     bot %d  human %d"
          % (report["scores"]["bot"], report["scores"]["human"]))
    print("  verdict:   %s" % report["verdict"])


def run_analyze(args):
    try:
        report, code = analyze(args.logfile)
    except UsageError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_human(report)
    return code


# -------------------------------------------------------------------- cli

def build_parser():
    parser = argparse.ArgumentParser(
        prog="inputseal",
        description="Was this game session played by a human, or a "
                    "script? Deterministic input-timing statistics "
                    "over a JSONL input log: interval entropy, "
                    "regularity, periodicity and burst analysis.")
    sub = parser.add_subparsers(dest="command")

    an = sub.add_parser("analyze", help="analyze one JSONL input log")
    an.add_argument("logfile", help="JSONL file of input events, each "
                                    "with a numeric 't' or 'ts' "
                                    "millisecond timestamp")
    an.add_argument("--json", action="store_true",
                    help="print the machine-readable JSON report")

    sub.add_parser("selftest", help="run the built-in test suite")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "analyze":
        return run_analyze(args)
    if args.command == "selftest":
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(
            [sys.executable, os.path.join(here, "selftest.py")]).returncode
    build_parser().print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
