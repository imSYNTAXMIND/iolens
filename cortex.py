#!/usr/bin/env python3
"""cortex — streaming predictor / anomaly ranker for long hex I/O captures.

    cortex gen  long.log --events 200000 --anomaly-at 0.62
    cortex scan long.log --top 5 --optimize --prompt report.txt

Deterministic half of the "AI" loop:

  1. symbolize events (op:addr) and fit a smoothed n-gram next-event model
  2. score every event with surprisal -log2 p(event | context)
  3. rank sliding windows with four independent features:
       - max surprisal      (first sighting of something)
       - p95 surprisal      (sustained surprise)
       - novelty            (symbol never seen before in the stream)
       - KL divergence      (window distribution vs global distribution)
  4. emit the top windows plus a bounded LLM prompt

Bounded memory: only window summaries are kept, never the whole capture.
"""

import argparse

import json
import math
import os
import sys
from collections import Counter, deque

from iolens import parse_line

ALPHA = 0.1


def symbol(rec, with_value=False):
    s = "%s:%s" % (rec["op"], rec["addr"])
    if with_value:
        s += ":%x" % rec["value"]
    return s


def iter_events(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            rec = parse_line(line)
            if rec:
                yield rec


# --------------------------------------------------------------- model

def build_counts(events, order, with_value=False):
    counts = {}
    ctx_total = Counter()
    sym_total = Counter()
    alphabet = set()
    history = deque(maxlen=order)
    for rec in events:
        sym = symbol(rec, with_value)
        alphabet.add(sym)
        sym_total[sym] += 1
        key = tuple(history)
        counts.setdefault(key, Counter())[sym] += 1
        ctx_total[key] += 1
        history.append(sym)
    return counts, ctx_total, sym_total, alphabet


def surprisal(counts, ctx_total, alphabet, key, sym):
    vocab = len(alphabet) + 1
    row = counts.get(key)
    total = ctx_total.get(key, 0)
    if not row or total == 0:
        return math.log2(vocab)
    return -math.log2((row.get(sym, 0) + ALPHA) / (total + ALPHA * vocab))


# --------------------------------------------------------------- scanning

def zscores(values):
    mu = sum(values) / len(values)
    var = sum((v - mu) ** 2 for v in values) / len(values)
    sd = math.sqrt(var) or 1e-9
    return mu, sd, [(v - mu) / sd for v in values]


def scan(events, order, window, stride, with_value=False, keep=8, warmup=1000, scores=None):
    if scores is None:
        counts, ctx_total, sym_total, alphabet = build_counts(events, order, with_value)
        vocab_bits = math.log2(len(alphabet) + 1)
    else:
        sym_total = Counter(symbol(r, with_value) for r in events)
        counts = ctx_total = alphabet = None
        vocab_bits = math.log2(len(sym_total) + 1)
    total_events = len(events)
    history = deque(maxlen=order)
    seen = set()
    buf = deque()
    windows = []
    idx = 0

    for rec in events:
        idx += 1
        sym = symbol(rec, with_value)
        if scores is None:
            s = surprisal(counts, ctx_total, alphabet, tuple(history), sym)
        else:
            s = float(scores[idx - 1]) if idx - 1 < len(scores) else vocab_bits
        history.append(sym)
        is_new = sym not in seen
        seen.add(sym)
        buf.append((rec["t"], s, sym, is_new))
        if len(buf) >= window and idx >= warmup:
            surprises = sorted(x[1] for x in buf)
            mean = sum(surprises) / window
            mx = surprises[-1]
            p95 = surprises[int(window * 0.95)]
            top = Counter(x[2] for x in buf)
            kl = 0.0
            for sym2, c in top.items():
                pw = c / window
                pg = max(sym_total[sym2], 0.5) / total_events
                kl += pw * math.log2(pw / pg)
            new = [(x[0], x[2]) for x in buf if x[3]]
            windows.append({
                "start": buf[0][0],
                "end": buf[-1][0],
                "mean": mean,
                "max": mx,
                "p95": p95,
                "kl": kl,
                "new": new[:6],
                "new_count": len(new),
                "top": top.most_common(4),
                "sample": [(x[0], x[1], x[2]) for x in list(buf)[:3]],
            })
        if len(buf) >= window:
            for _ in range(stride):
                if buf:
                    buf.popleft()

    if not windows:
        return {"events": total_events, "windows": [], "order": order, "window": window, "top": []}

    for key in ("max", "p95", "kl"):
        mu, sd, zs = zscores([w[key] for w in windows])
        for w, z in zip(windows, zs):
            w["z_" + key] = z
    for w in windows:
        w["score"] = (0.7 * w["z_max"] + 0.4 * w["z_p95"] +
                      0.8 * w["z_kl"] + 1.5 * w["new_count"])

    # Non-maximum suppression: overlapping windows describe the same burst.
    selected = []
    for w in sorted(windows, key=lambda x: x["score"], reverse=True):
        if any(min(w["end"], s["end"]) - max(w["start"], s["start"]) >
               0.5 * min(w["end"] - w["start"], s["end"] - s["start"]) for s in selected):
            continue
        selected.append(w)
        if len(selected) >= keep:
            break

    return {
        "events": total_events,
        "duration": windows[-1]["end"] - windows[0]["start"],
        "order": order,
        "window": window,
        "stride": stride,
        "windows": len(windows),
        "top": selected,
    }


# --------------------------------------------------------------- optimizer

def heldout_surprisal(events, order, with_value=False):
    split = int(len(events) * 0.9)
    train, test = events[:split], events[split:]
    counts, ctx_total, _sym, alphabet = build_counts(train, order, with_value)
    history = deque(maxlen=order)
    total = 0.0
    for rec in test:
        sym = symbol(rec, with_value)
        total += surprisal(counts, ctx_total, alphabet, tuple(history), sym)
        history.append(sym)
    return total / max(1, len(test))


def optimize(events, with_value=False, orders=(1, 2, 3, 4)):
    """Model selection on a time holdout: pick n-gram order by held-out
    surprisal. Window size is reported, not optimized, because it has no
    ground truth without labels."""
    results = [(order, heldout_surprisal(events, order, with_value)) for order in orders]
    results.sort(key=lambda x: x[1])
    return results


# --------------------------------------------------------------- prompt

def build_prompt(report, name):
    lines = [
        "You are analyzing a long hexadecimal I/O capture (%s)." % name,
        "A smoothed %d-gram predictor scored %d events in %d windows." %
        (report["order"], report["events"], report["windows"]),
        "",
        "Top candidate windows: rank, time, z-scores, novelty, dominant symbols.",
    ]
    for i, w in enumerate(report["top"], 1):
        top = ", ".join("%s×%d" % (s, c) for s, c in w["top"])
        lines.append(
            "%d. t=%.3f..%.3f  score=%.2f  z[max=%.2f p95=%.2f kl=%.2f]  new=%d  %s" %
            (i, w["start"], w["end"], w["score"], w["z_max"], w["z_p95"],
             w["z_kl"], w["new_count"], top))
        for t, s, sym in w["sample"]:
            lines.append("     t=%.3f  surprisal=%.2f  %s" % (t, s, sym))
        if w["new"]:
            lines.append("     first-seen: " + ", ".join(
                "%s@%.3f" % (sym, t) for t, sym in w["new"]))
    lines += [
        "",
        "Rules:",
        "- Cite window numbers and timestamps for every claim.",
        "- Distinguish observation (counts above) from inference.",
        "- If the evidence is insufficient, say what extra capture would decide it.",
        "",
        "Question: what process or device behavior best explains the highest-ranked window?",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------- generator

def generate(path, events, anomaly_at, seed=7):
    import random
    rnd = random.Random(seed)
    t = 0.0
    normal = [
        ("OUT", "0x3f8"), ("OUT", "0x3fb"), ("OUT", "0x3f8"), ("OUT", "0x3f9"),
        ("OUT", "0x3fb"), ("OUT", "0x3fa"), ("OUT", "0x3fb"), ("OUT", "0x3f8"),
        ("MW", "0xfee00000"), ("MW", "0xfee00080"), ("MR", "0xfee00030"),
        ("IN", "0x3fd"),
    ]
    anomaly_at = int(events * anomaly_at)
    pos = 0
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(events):
            t += 0.01
            if i == anomaly_at:
                for k in range(400):
                    fh.write("%.3f OUT 0x2f8 0x%02x\n" % (t + k * 0.001, 0x41 + (k % 26)))
                t += 0.4
            if i % 997 == 0:
                fh.write("%.3f OUT 0x3f8 0x0d\n" % t)
                fh.write("%.3f OUT 0x3f8 0x0a\n" % (t + 0.001))
                continue
            if rnd.random() < 0.85:
                op, addr = normal[pos]
                pos = (pos + 1) % len(normal)
            else:
                op, addr = normal[rnd.randrange(len(normal))]
            if op in ("MR", "MW"):
                value = rnd.randrange(0, 4)
                fh.write("%.3f %s %s 0x%08x\n" % (t, op, addr, value))
            else:
                fh.write("%.3f %s %s 0x%02x\n" % (t, op, addr, rnd.randrange(0, 256)))


# --------------------------------------------------------------- CLI

def cmd_gen(args):
    generate(args.out, args.events, args.anomaly_at)
    size = os.path.getsize(args.out)
    print("wrote %s: %d events, %.1f MiB" % (args.out, args.events, size / 1048576))
    return 0


def cmd_scan(args):
    events = list(iter_events(args.capture))
    if not events:
        print("no events parsed", file=sys.stderr)
        return 1
    scores = None
    if args.scores:
        with open(args.scores, encoding="utf-8") as fh:
            blob = json.load(fh)
        scores = blob.get("scores", []) if isinstance(blob, dict) else blob
        if len(scores) != len(events):
            print("warning: %d scores for %d events; tail falls back to uniform" %
                  (len(scores), len(events)), file=sys.stderr)
    report = scan(events, args.order, args.window, max(1, args.window // 2),
                  args.with_value, args.top, args.warmup, scores)
    print("events=%d duration=%.1fs windows=%d order=%d window=%d" %
          (report["events"], report["duration"], report["windows"],
           report["order"], report["window"]))
    if not report["top"]:
        print("capture too short for one window")
        return 1
    for i, w in enumerate(report["top"], 1):
        top = ", ".join("%s×%d" % (s, c) for s, c in w["top"])
        print("%2d  t=%8.3f..%-8.3f score=%6.2f  z[max=%+5.2f p95=%+5.2f kl=%+5.2f] new=%d  %s" %
              (i, w["start"], w["end"], w["score"], w["z_max"], w["z_p95"],
               w["z_kl"], w["new_count"], top))
    if args.optimize:
        print("\norder  held-out surprisal (bits/event, lower is better)")
        for order, score in optimize(events, args.with_value):
            print("  %d    %.4f" % (order, score))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
    if args.prompt:
        with open(args.prompt, "w", encoding="utf-8") as fh:
            fh.write(build_prompt(report, args.capture) + "\n")
        print("\nprompt written to %s" % args.prompt)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="cortex", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen", help="write a synthetic long capture")
    g.add_argument("out")
    g.add_argument("--events", type=int, default=200000)
    g.add_argument("--anomaly-at", type=float, default=0.62)
    g.set_defaults(func=cmd_gen)

    s = sub.add_parser("scan", help="rank windows by surprisal/novelty/KL")
    s.add_argument("capture")
    s.add_argument("--order", type=int, default=3)
    s.add_argument("--window", type=int, default=256)
    s.add_argument("--top", type=int, default=5)
    s.add_argument("--warmup", type=int, default=1000,
                   help="skip windows before this many events (cold start)")
    s.add_argument("--scores", help="JSON from colab/train_seq.py (per-event surprisal)")
    s.add_argument("--with-value", action="store_true")
    s.add_argument("--optimize", action="store_true")
    s.add_argument("--json")
    s.add_argument("--prompt")
    s.set_defaults(func=cmd_scan)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
