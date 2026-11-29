#!/usr/bin/env python3
"""selftest - built-in test suite for inputseal.

Generates deterministic synthetic input logs (human-like, metronome
bot, loop bot, hybrid) with fixed-seed random generators, runs
inputseal.py against them as a subprocess, and checks verdicts, exit
codes, key metrics, error paths and byte-for-byte determinism.
Pure standard library. Exits non-zero on any failure.
"""

import json
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "inputseal.py")

RESULTS = []


def check(name, condition, extra=""):
    RESULTS.append((name, bool(condition)))
    print("%s %s %s" % ("ok  " if condition else "FAIL", name, extra))


def run(*argv):
    return subprocess.run([sys.executable, TOOL, *argv],
                          capture_output=True, text=True)


def run_json(*argv):
    proc = run(*argv, "--json")
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        return proc.returncode, None


# -------------------------------------------------------------- fixtures

def human_intervals(rng, count):
    """Clamped-gaussian intervals with pauses and bursts."""
    out = []
    for _ in range(count):
        iv = rng.gauss(260.0, 110.0)
        r = rng.random()
        if r < 0.05:
            iv *= rng.uniform(4.0, 10.0)     # pause: look away, think
        elif r < 0.10:
            iv *= 0.25                        # burst: fast double-action
        out.append(min(max(iv, 15.0), 5000.0))
    return out


def metronome_intervals(rng, count):
    return [250.0 + rng.uniform(-2.0, 2.0) for _ in range(count)]


def loop_intervals(rng, count):
    pattern = [120.0, 300.0, 88.0, 450.0, 200.0]
    return [pattern[i % len(pattern)] + rng.uniform(-1.0, 1.0)
            for i in range(count)]


def write_log(path, intervals, key="t", extra_fields=False, shuffle=False):
    """Turn an interval list into a JSONL event log."""
    stamps = [1000.0]
    for iv in intervals:
        stamps.append(stamps[-1] + iv)
    rows = []
    for t in stamps:
        row = {key: t}
        if extra_fields:
            row["type"] = "keydown"
            row["key"] = "space"
        rows.append(row)
    if shuffle:
        rng = random.Random(99)
        rng.shuffle(rows)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return path


def main():
    tmp = tempfile.mkdtemp(prefix="inputseal-selftest-")

    human_path = write_log(os.path.join(tmp, "human.jsonl"),
                           human_intervals(random.Random(20261129), 650))
    metro_path = write_log(os.path.join(tmp, "metronome.jsonl"),
                           metronome_intervals(random.Random(7), 600))
    loop_path = write_log(os.path.join(tmp, "loop.jsonl"),
                          loop_intervals(random.Random(11), 600))
    hybrid_ivs = (human_intervals(random.Random(4242), 420)
                  + metronome_intervals(random.Random(8), 180))
    hybrid_path = write_log(os.path.join(tmp, "hybrid.jsonl"), hybrid_ivs)

    # --- human fixture -------------------------------------------------
    code, rep = run_json("analyze", human_path)
    check("human verdict is HUMAN-LIKE",
          rep and rep["verdict"] == "HUMAN-LIKE",
          "got %s" % (rep and rep["verdict"]))
    check("human exit code 0", code == 0, "got %d" % code)
    check("human CV is human-like (> 0.35)",
          rep and rep["metrics"]["cv"] > 0.35,
          "cv=%s" % (rep and rep["metrics"]["cv"]))
    check("human entropy is high (> 4.6 bits)",
          rep and rep["metrics"]["entropy_bits"] > 4.6,
          "entropy=%s" % (rep and rep["metrics"]["entropy_bits"]))
    check("human bot score is 0",
          rep and rep["scores"]["bot"] == 0,
          "bot=%s" % (rep and rep["scores"]["bot"]))

    # --- metronome bot -------------------------------------------------
    code, rep = run_json("analyze", metro_path)
    check("metronome verdict is BOT-LIKE",
          rep and rep["verdict"] == "BOT-LIKE",
          "got %s" % (rep and rep["verdict"]))
    check("metronome exit code 1", code == 1, "got %d" % code)
    check("metronome mode share > 0.9",
          rep and rep["metrics"]["mode_share"] > 0.9,
          "mode=%s" % (rep and rep["metrics"]["mode_share"]))
    check("metronome CV < 0.02",
          rep and rep["metrics"]["cv"] < 0.02,
          "cv=%s" % (rep and rep["metrics"]["cv"]))

    # --- loop bot ------------------------------------------------------
    code, rep = run_json("analyze", loop_path)
    check("loop verdict is BOT-LIKE",
          rep and rep["verdict"] == "BOT-LIKE",
          "got %s" % (rep and rep["verdict"]))
    check("loop exit code 1", code == 1, "got %d" % code)
    check("loop autocorr_max > 0.7 (period-5 loop)",
          rep and rep["metrics"]["autocorr_max"] > 0.7,
          "autocorr_max=%s" % (rep and rep["metrics"]["autocorr_max"]))

    # --- hybrid --------------------------------------------------------
    code, rep = run_json("analyze", hybrid_path)
    check("hybrid verdict is at least SUSPICIOUS",
          rep and rep["verdict"] in ("SUSPICIOUS", "BOT-LIKE"),
          "got %s" % (rep and rep["verdict"]))
    check("hybrid exit code 1", code == 1, "got %d" % code)
    check("hybrid bot score >= 3",
          rep and rep["scores"]["bot"] >= 3,
          "bot=%s" % (rep and rep["scores"]["bot"]))

    # --- too few events --------------------------------------------------
    few_path = write_log(os.path.join(tmp, "few.jsonl"),
                         human_intervals(random.Random(5), 19))
    proc = run("analyze", few_path)
    check("20 events -> exit 2", proc.returncode == 2,
          "got %d" % proc.returncode)
    check("20 events -> INSUFFICIENT in output",
          "INSUFFICIENT" in proc.stdout,
          proc.stdout.strip().splitlines()[-1] if proc.stdout else "")
    code, rep = run_json("analyze", few_path)
    check("20 events -> JSON verdict INSUFFICIENT",
          code == 2 and rep and rep["verdict"] == "INSUFFICIENT")

    # --- exactly 50 events is enough -------------------------------------
    fifty_path = write_log(os.path.join(tmp, "fifty.jsonl"),
                           human_intervals(random.Random(6), 49))
    proc = run("analyze", fifty_path)
    check("50 events -> analyzed (exit != 2)", proc.returncode != 2,
          "got %d" % proc.returncode)

    # --- bad input -------------------------------------------------------
    bad_path = os.path.join(tmp, "bad.jsonl")
    with open(bad_path, "w", encoding="utf-8") as fh:
        fh.write('{"t": 1000}\n{"t": 1200}\nthis is not json\n')
    proc = run("analyze", bad_path)
    check("bad JSON -> exit 2", proc.returncode == 2,
          "got %d" % proc.returncode)
    check("bad JSON -> stderr names line 3",
          "line 3" in proc.stderr, proc.stderr.strip())

    nots_path = os.path.join(tmp, "nots.jsonl")
    with open(nots_path, "w", encoding="utf-8") as fh:
        fh.write('{"t": 1000}\n{"type": "keydown"}\n')
    proc = run("analyze", nots_path)
    check("missing t/ts -> exit 2", proc.returncode == 2,
          "got %d" % proc.returncode)
    check("missing t/ts -> stderr names line 2",
          "line 2" in proc.stderr, proc.stderr.strip())

    proc = run("analyze", os.path.join(tmp, "does-not-exist.jsonl"))
    check("missing file -> exit 2", proc.returncode == 2,
          "got %d" % proc.returncode)

    # --- 'ts' key and extra fields ---------------------------------------
    ts_path = write_log(os.path.join(tmp, "human-ts.jsonl"),
                        human_intervals(random.Random(20261129), 650),
                        key="ts", extra_fields=True)
    code, rep = run_json("analyze", ts_path)
    check("'ts' key + extra fields -> HUMAN-LIKE exit 0",
          code == 0 and rep and rep["verdict"] == "HUMAN-LIKE",
          "got code=%d verdict=%s" % (code, rep and rep["verdict"]))

    # --- unsorted input ----------------------------------------------------
    shuffled_path = write_log(os.path.join(tmp, "human-shuffled.jsonl"),
                              human_intervals(random.Random(20261129), 650),
                              shuffle=True)
    code_s, rep_s = run_json("analyze", shuffled_path)
    code_h, rep_h = run_json("analyze", human_path)
    check("unsorted log -> same metrics as sorted",
          rep_s and rep_h
          and rep_s["metrics"] == rep_h["metrics"]
          and rep_s["verdict"] == rep_h["verdict"])

    # --- determinism -------------------------------------------------------
    p1 = run("analyze", human_path, "--json")
    p2 = run("analyze", human_path, "--json")
    check("same file twice -> byte-identical JSON report",
          p1.stdout == p2.stdout and p1.returncode == p2.returncode)

    # --- duplicate timestamps ----------------------------------------------
    dup_ivs = human_intervals(random.Random(31), 300)
    dup_path = write_log(os.path.join(tmp, "dup.jsonl"), dup_ivs)
    with open(dup_path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    rows[10]["t"] = rows[9]["t"]          # force a duplicate timestamp
    rows[50]["t"] = rows[49]["t"]
    with open(dup_path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    proc = run("analyze", dup_path)
    check("duplicate timestamps -> no crash (exit 0 or 1)",
          proc.returncode in (0, 1), "got %d" % proc.returncode)

    # --- help / delegation ---------------------------------------------------
    proc = run("--help")
    check("--help exits 0", proc.returncode == 0,
          "got %d" % proc.returncode)

    passed = sum(1 for _, ok in RESULTS if ok)
    print("selftest: %d/%d passed" % (passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
