#!/usr/bin/env python3
"""iolens — convert and diff hexadecimal port / MMIO captures.

    iolens parse capture.log -o capture.json
    iolens diff a.json b.json [--only-diff] [--step N] [--prompt]

Log format, one record per line (blank lines and # comments ignored):

    0.000 OUT 0x3f8 0x41
    0.010 IN  0x3f8 0x00
    0.400 MW  0xfee00000 0x00000020

Value width is inferred from the hex digit count (0x41 -> 1 byte,
0x00000020 -> 4 bytes).  The viewer (index.html) reads the same JSON.
"""

import argparse
import json
import math
import re
import sys

LINE_RE = re.compile(
    r"^\s*(\d*\.?\d+)\s+([A-Za-z_]+)\s+(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)\s*$"
)

GAP = -1


def parse_value(hex_str):
    return int(hex_str, 16)


def hex_width(hex_str):
    return max(1, (len(hex_str) - 2 + 1) // 2)


def parse_line(line):
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    m = LINE_RE.match(line)
    if not m:
        return None
    return {
        "t": float(m.group(1)),
        "op": m.group(2).upper(),
        "addr": m.group(3).lower(),
        "value": parse_value(m.group(4)),
        "width": hex_width(m.group(4)),
    }


def parse_log(text):
    return [r for r in (parse_line(line) for line in text.splitlines()) if r]


def normalize(records):
    out = []
    for r in records:
        value = parse_value(r["value"]) if isinstance(r["value"], str) else int(r["value"])
        out.append({
            "t": float(r.get("t", 0)),
            "op": str(r.get("op", "?")).upper(),
            "addr": str(r.get("addr", "0x0")).lower(),
            "value": value,
            "width": int(r.get("width") or hex_width(hex(value))),
        })
    return out


def key(rec):
    return "%s|%s|%d" % (rec["op"], rec["addr"], rec["width"])


def score(a, b):
    if key(a) != key(b):
        return -4
    return 4 if a["value"] == b["value"] else 2


def align(A, B):
    n, m = len(A), len(B)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    bt = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = GAP * i
        bt[i][0] = 1
    for j in range(1, m + 1):
        dp[0][j] = GAP * j
        bt[0][j] = 2
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            diag = dp[i - 1][j - 1] + score(A[i - 1], B[j - 1])
            up = dp[i - 1][j] + GAP
            left = dp[i][j - 1] + GAP
            if diag >= up and diag >= left:
                dp[i][j], bt[i][j] = diag, 0
            elif up >= left:
                dp[i][j], bt[i][j] = up, 1
            else:
                dp[i][j], bt[i][j] = left, 2

    rows, i, j = [], n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and bt[i][j] == 0:
            a, b = A[i - 1], B[j - 1]
            kind = "same" if a["value"] == b["value"] else "value"
            rows.append({"a": a, "b": b, "kind": kind})
            i, j = i - 1, j - 1
        elif i > 0 and (j == 0 or bt[i][j] == 1):
            rows.append({"a": A[i - 1], "b": None, "kind": "onlyA"})
            i -= 1
        else:
            rows.append({"a": None, "b": B[j - 1], "kind": "onlyB"})
            j -= 1
    rows.reverse()
    return merge_targets(rows)


def merge_targets(rows):
    out, i = [], 0
    while i < len(rows):
        cur = rows[i]
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if (nxt and cur["kind"] == "onlyA" and nxt["kind"] == "onlyB"
                and cur["a"]["op"] == nxt["b"]["op"]
                and cur["a"]["width"] == nxt["b"]["width"]):
            out.append({"a": cur["a"], "b": nxt["b"], "kind": "target"})
            i += 2
        elif (nxt and cur["kind"] == "onlyB" and nxt["kind"] == "onlyA"
                and cur["b"]["op"] == nxt["a"]["op"]
                and cur["b"]["width"] == nxt["a"]["width"]):
            out.append({"a": nxt["a"], "b": cur["b"], "kind": "target"})
            i += 2
        else:
            out.append(cur)
            i += 1
    return out


def popcount(x):
    return bin(x & 0xFFFFFFFF).count("1")


def hamming(rows):
    bits = pairs = 0
    for r in rows:
        if r["a"] and r["b"] and key(r["a"]) == key(r["b"]):
            bits += popcount(r["a"]["value"] ^ r["b"]["value"])
            pairs += 1
    return bits, pairs


def levenshtein(xs, ys):
    prev = list(range(len(ys) + 1))
    for i, x in enumerate(xs, 1):
        cur = [i]
        for j, y in enumerate(ys, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def entropy(records):
    if not records:
        return 0.0
    counts = {}
    for r in records:
        counts[r["value"]] = counts.get(r["value"], 0) + 1
    total = len(records)
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def stats(rows, A, B):
    counts = {"same": 0, "value": 0, "target": 0, "onlyA": 0, "onlyB": 0}
    for r in rows:
        counts[r["kind"]] += 1
    changed = counts["value"] + counts["target"] + counts["onlyA"] + counts["onlyB"]
    bits, pairs = hamming(rows)
    return {
        "counts": counts,
        "total": len(rows),
        "changed": changed,
        "change_rate": changed / len(rows) if rows else 0,
        "hamming_bits": bits,
        "hamming_pairs": pairs,
        "levenshtein": levenshtein([r["value"] for r in A], [r["value"] for r in B]),
        "entropy_a": entropy(A),
        "entropy_b": entropy(B),
        "records_a": len(A),
        "records_b": len(B),
    }


def fmt(value, width):
    return "0x" + ("%0*x" % (max(2, width * 2), value & 0xFFFFFFFF)).upper()


def fmt_addr(addr):
    return "0x" + addr[2:].upper() if addr.lower().startswith("0x") else addr.upper()


def describe(rec):
    direction = "read" if rec["op"].endswith("R") else "write"
    return "%s %s %s %s" % (rec["op"], fmt_addr(rec["addr"]), direction,
                            fmt(rec["value"], rec["width"]))


def explain(row, index):
    a, b, kind = row["a"], row["b"], row["kind"]
    if kind == "same":
        return "Step %d: %s in both captures. No difference." % (index, describe(a))
    if kind == "value":
        x = a["value"] ^ b["value"]
        bits = popcount(x)
        return ("Step %d: same operation on %s, different value: A=%s B=%s, "
                "XOR=%s (%d bit%s changed)." %
                (index, fmt_addr(a["addr"]), fmt(a["value"], a["width"]),
                 fmt(b["value"], b["width"]), fmt(x, b["width"]), bits,
                 "" if bits == 1 else "s"))
    if kind == "target":
        return "Step %d: retargeted: A=%s; B=%s." % (index, describe(a), describe(b))
    if kind == "onlyA":
        return "Step %d: only in A: %s." % (index, describe(a))
    return "Step %d: only in B: %s." % (index, describe(b))


def build_prompt(rows, index, st, name_a, name_b):
    lo = max(0, index - 3)
    hi = min(len(rows) - 1, index + 3)
    lines = []
    for i in range(lo, hi + 1):
        r = rows[i]
        a = describe(r["a"]) if r["a"] else "—"
        b = describe(r["b"]) if r["b"] else "—"
        lines.append("%s [%d] %-7s | A: %s | B: %s" %
                     (">>" if i == index else "  ", i, r["kind"], a, b))
    return "\n".join([
        "Two hexadecimal I/O captures are aligned below.",
        "A = %s (%d records), B = %s (%d records)." %
        (name_a, st["records_a"], name_b, st["records_b"]),
        "Legend: green=same, amber=value change, orange=retargeted address,",
        "red=only in A, blue=only in B.",
        "",
        "Stats: changed %d/%d (%.1f%%), Hamming %d bits over %d comparable ops, "
        "Levenshtein %d, entropy A %.2f / B %.2f." %
        (st["changed"], st["total"], st["change_rate"] * 100, st["hamming_bits"],
         st["hamming_pairs"], st["levenshtein"], st["entropy_a"], st["entropy_b"]),
        "",
        "Window around step %d:" % index,
        "\n".join(lines),
        "",
        "Question: explain the current step and what the difference implies about the device or driver behavior.",
    ])


def load(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return normalize(data if isinstance(data, list) else data.get("records", []))


def cmd_parse(args):
    with open(args.input, encoding="utf-8") as fh:
        records = parse_log(fh.read())
    payload = {"name": args.name or args.input, "records": records}
    text = json.dumps(payload, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0


def cmd_diff(args):
    A, B = load(args.a), load(args.b)
    rows = align(A, B)
    st = stats(rows, A, B)
    for i, r in enumerate(rows):
        if args.only_diff and r["kind"] == "same":
            continue
        a = describe(r["a"]) if r["a"] else "—"
        b = describe(r["b"]) if r["b"] else "—"
        print("%3d  %-7s  %-30s | %s" % (i, r["kind"], a, b))
    c = st["counts"]
    print("\nchanged %d/%d (%.1f%%)  same=%d value=%d target=%d onlyA=%d onlyB=%d" %
          (st["changed"], st["total"], st["change_rate"] * 100,
           c["same"], c["value"], c["target"], c["onlyA"], c["onlyB"]))
    print("hamming %d bits / %d pairs  levenshtein %d  entropy %.2f / %.2f" %
          (st["hamming_bits"], st["hamming_pairs"], st["levenshtein"],
           st["entropy_a"], st["entropy_b"]))
    if args.prompt:
        index = args.step if args.step is not None else 0
        print("\n" + explain(rows[index], index))
        print("\n" + build_prompt(rows, index, st, args.a, args.b))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="iolens", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("parse", help="convert a text capture to JSON")
    pp.add_argument("input")
    pp.add_argument("-o", "--output")
    pp.add_argument("--name")
    pp.set_defaults(func=cmd_parse)

    pd = sub.add_parser("diff", help="align and diff two JSON captures")
    pd.add_argument("a")
    pd.add_argument("b")
    pd.add_argument("--only-diff", action="store_true")
    pd.add_argument("--step", type=int)
    pd.add_argument("--prompt", action="store_true")
    pd.set_defaults(func=cmd_diff)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
