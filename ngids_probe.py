#!/usr/bin/env python3
"""ngids_probe — does surprisal actually find the labeled intrusions?

Builds an n-gram predictor on the first 90% of the stream, scores the last
10%, then reports window-level precision@k and event-level AUC against the
dataset's `intrusion` column.  This is the check that matters before
training anything bigger: if the math does not separate the labels, a
transformer will not magically fix the target.
"""

import argparse
import json
import math
from collections import Counter, deque

import numpy as np


def load(out):
    ids = np.load(out + "/ngids_ids.npy")
    labels = np.load(out + "/ngids_labels.npy")
    return ids, labels


def surprisal_stream(train, test, order=2, alpha=0.1):
    vocab = int(max(train.max(), test.max())) + 2
    counts, ctx_total, history = {}, Counter(), deque(maxlen=order)
    for sid in train:
        key = tuple(history)
        counts.setdefault(key, Counter())[int(sid)] += 1
        ctx_total[key] += 1
        history.append(int(sid))
    out = np.empty(len(test), dtype=np.float32)
    for i, sid in enumerate(test):
        key = tuple(history)
        row = counts.get(key)
        total = ctx_total.get(key, 0)
        if row and total:
            p = (row.get(int(sid), 0) + alpha) / (total + alpha * vocab)
        else:
            p = 1.0 / vocab
        out[i] = -math.log2(p)
        history.append(int(sid))
    return out


def auc(scores, labels):
    order = np.argsort(scores)
    ranks = np.empty(len(scores), dtype=np.float64)
    ranks[order] = np.arange(1, len(scores) + 1)
    n1 = int(labels.sum())
    n0 = len(labels) - n1
    if n1 == 0 or n0 == 0:
        return float("nan")
    return float((ranks[labels == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def windows(scores, labels, width, stride):
    rows = []
    for i in range(0, len(scores) - width, stride):
        seg = scores[i:i + width]
        rows.append({
            "i": i,
            "mean": float(seg.mean()),
            "max": float(seg.max()),
            "rate": float(labels[i:i + width].mean()),
        })
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="/tmp/opencode/ngids_data")
    p.add_argument("--order", type=int, default=2)
    p.add_argument("--window", type=int, default=256)
    p.add_argument("--top", type=int, default=20)
    args = p.parse_args()

    ids, labels = load(args.data)
    split = int(len(ids) * 0.9)
    train, test = ids[:split], ids[split:]
    test_labels = labels[split:]
    print("events=%d train=%d test=%d base_rate=%.3f%%" %
          (len(ids), split, len(test), 100 * test_labels.mean()))

    sur = surprisal_stream(train, test, args.order)
    print("event AUC = %.3f" % auc(sur, test_labels))

    rows = windows(sur, test_labels, args.window, args.window // 2)
    base = float(test_labels.mean())
    for key in ("mean", "max"):
        top = sorted(rows, key=lambda r: r[key], reverse=True)[:args.top]
        rate = float(np.mean([r["rate"] for r in top]))
        hit = float(np.mean([r["rate"] > 2 * base for r in top]))
        print("window %-4s: top-%d anomaly rate %.1f%% (base %.1f%%)  lift %.1fx  windows>2x base %.0f%%" %
              (key, args.top, 100 * rate, 100 * base, rate / max(base, 1e-9), 100 * hit))

    print("\ntop 8 windows by mean surprisal:")
    for r in sorted(rows, key=lambda r: r["mean"], reverse=True)[:8]:
        print("  i=%-8d mean=%5.2f max=%5.2f anomaly=%.1f%%" %
              (r["i"], r["mean"], r["max"], 100 * r["rate"]))
    print("\ntop 8 windows by event anomaly rate:")
    for r in sorted(rows, key=lambda r: r["rate"], reverse=True)[:8]:
        print("  i=%-8d mean=%5.2f max=%5.2f anomaly=%.1f%%" %
              (r["i"], r["mean"], r["max"], 100 * r["rate"]))


if __name__ == "__main__":
    main()
