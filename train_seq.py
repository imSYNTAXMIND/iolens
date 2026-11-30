#!/usr/bin/env python3
"""train_seq — small transformer next-event predictor for symbolized I/O captures.

Trains a causal transformer on the symbol stream (op:addr), reports held-out
bits/event against an n-gram baseline, and exports:

    predictor.pt   weights + vocab + config
    scores.json    per-event surprisal for the whole capture
    metrics.json   val bits/event, params, timing

Local smoke test:
    python train_seq.py --synth-events 50000 --out /tmp/out \
        --epochs 2 --block 128 --d-model 64 --layers 2

Colab: the notebook runs the same code with a T4 and the full capture.
"""

import argparse
import json
import math
import os
import random
import sys
import time
from collections import Counter, deque

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

LN2 = math.log(2.0)


# --------------------------------------------------------------- data

def parse_line(line):
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    parts = line.split()
    if len(parts) != 4:
        return None
    try:
        return {
            "t": float(parts[0]),
            "op": parts[1].upper(),
            "addr": parts[2].lower(),
            "value": int(parts[3], 16),
        }
    except ValueError:
        return None


def symbol(rec):
    return "%s:%s" % (rec["op"], rec["addr"])


def load_capture(path):
    events = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            rec = parse_line(line)
            if rec:
                events.append(rec)
    return events


def generate_synthetic(n, anomaly_at=0.62, seed=7):
    rnd = random.Random(seed)
    normal = [
        ("OUT", "0x3f8"), ("OUT", "0x3fb"), ("OUT", "0x3f8"), ("OUT", "0x3f9"),
        ("OUT", "0x3fb"), ("OUT", "0x3fa"), ("OUT", "0x3fb"), ("OUT", "0x3f8"),
        ("MW", "0xfee00000"), ("MW", "0xfee00080"), ("MR", "0xfee00030"),
        ("IN", "0x3fd"),
    ]
    events, pos, t = [], 0, 0.0
    anomaly_at = int(n * anomaly_at)
    for i in range(n):
        t += 0.01
        if i == anomaly_at:
            for k in range(400):
                events.append({"t": t + k * 0.001, "op": "OUT",
                               "addr": "0x2f8", "value": 0x41 + (k % 26)})
            t += 0.4
        if i % 997 == 0:
            events.append({"t": t, "op": "OUT", "addr": "0x3f8", "value": 0x0d})
            events.append({"t": t + 0.001, "op": "OUT", "addr": "0x3f8", "value": 0x0a})
            continue
        if rnd.random() < 0.85:
            op, addr = normal[pos]
            pos = (pos + 1) % len(normal)
        else:
            op, addr = normal[rnd.randrange(len(normal))]
        events.append({"t": t, "op": op, "addr": addr,
                       "value": rnd.randrange(0, 256)})
    return events


class BlockDS(Dataset):
    def __init__(self, ids, block, starts):
        self.ids = ids
        self.block = block
        self.starts = starts

    def __len__(self):
        return len(self.starts)

    def __getitem__(self, i):
        s = self.starts[i]
        return torch.from_numpy(self.ids[s:s + self.block].copy())


# --------------------------------------------------------------- model

class TinyGPT(nn.Module):
    def __init__(self, vocab, block, d=256, layers=4, heads=4, ff=1024, dropout=0.1):
        super().__init__()
        self.tok = nn.Embedding(vocab, d)
        self.pos = nn.Embedding(block, d)
        self.drop = nn.Dropout(dropout)
        self.blocks = nn.ModuleList([
            nn.TransformerEncoderLayer(d, heads, ff, dropout,
                                       activation="gelu", batch_first=True,
                                       norm_first=True)
            for _ in range(layers)
        ])
        self.ln = nn.LayerNorm(d)
        self.head = nn.Linear(d, vocab, bias=False)
        self.block = block
        self.vocab = vocab

    def forward(self, idx):
        b, t = idx.shape
        if t > self.block:
            raise ValueError("sequence longer than block")
        pos = torch.arange(t, device=idx.device)
        x = self.drop(self.tok(idx) + self.pos(pos)[None, :, :])
        mask = torch.triu(torch.ones(t, t, dtype=torch.bool, device=idx.device), 1)
        for blk in self.blocks:
            x = blk(x, src_mask=mask)
        return self.head(self.ln(x))


# --------------------------------------------------------------- training

def bits_per_event(total_nats, tokens):
    return (total_nats / max(1, tokens)) / LN2


@torch.no_grad()
def evaluate(model, ids, block, batch, device):
    starts = list(range(0, len(ids) - block, block))
    if not starts:
        return float("nan")
    total, tokens = 0.0, 0
    model.eval()
    for i in range(0, len(starts), batch):
        chunk = starts[i:i + batch]
        x = torch.stack([torch.from_numpy(ids[s:s + block].copy()) for s in chunk]).to(device)
        logits = model(x[:, :-1])
        total += F.cross_entropy(logits.reshape(-1, logits.size(-1)),
                                 x[:, 1:].reshape(-1), reduction="sum").item()
        tokens += x[:, 1:].numel()
    return bits_per_event(total, tokens)


def ngram_baseline(ids, order=3, alpha=0.1):
    split = int(len(ids) * 0.9)
    train, test = ids[:split], ids[split:]
    vocab = int(max(ids.max(), 0)) + 2
    counts, ctx_total, history = {}, Counter(), deque(maxlen=order)
    for sym in train:
        key = tuple(history)
        counts.setdefault(key, Counter())[int(sym)] += 1
        ctx_total[key] += 1
        history.append(int(sym))
    total, n = 0.0, 0
    for sym in test:
        key = tuple(history)
        total += -math.log((counts.get(key, {}).get(int(sym), 0) + alpha) /
                           (ctx_total.get(key, 0) + alpha * vocab))
        history.append(int(sym))
        n += 1
    return (total / max(1, n)) / LN2


def train_model(ids, args, device):
    n = len(ids)
    split = int(n * 0.9)
    train_ids, val_ids = ids[:split], ids[split:]
    block = args.block

    starts = list(range(0, len(train_ids) - block, block))
    random.Random(args.seed).shuffle(starts)
    ds = BlockDS(train_ids, block, starts)
    dl = DataLoader(ds, batch_size=args.batch, shuffle=False, drop_last=True,
                    num_workers=0, pin_memory=(device.type == "cuda"))

    model = TinyGPT(len(TRAIN_VOCAB), block, args.d_model, args.layers,
                    args.heads, args.ff, args.dropout).to(device)
    params = sum(p.numel() for p in model.parameters())
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    total_steps = max(1, len(dl) * args.epochs)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=total_steps)
    amp = device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=amp)

    print("params=%d train_blocks=%d val_events=%d device=%s" %
          (params, len(starts), len(val_ids), device))
    best = float("inf")
    for epoch in range(1, args.epochs + 1):
        model.train()
        t0 = time.time()
        run, seen = 0.0, 0
        for x in dl:
            x = x.to(device, non_blocking=True)
            inp, tgt = x[:, :-1], x[:, 1:]
            with torch.amp.autocast("cuda", enabled=amp):
                logits = model(inp)
                loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), tgt.reshape(-1))
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            run += loss.item() * tgt.numel()
            seen += tgt.numel()
        val = evaluate(model, val_ids, block, args.batch, device)
        print("epoch %d/%d  train %.3f bits/event  val %.3f  %.1fs" %
              (epoch, args.epochs, bits_per_event(run, seen), val, time.time() - t0))
        if val < best:
            best = val
            torch.save({
                "state_dict": model.state_dict(),
                "vocab": TRAIN_VOCAB,
                "config": {
                    "block": block, "d_model": args.d_model, "layers": args.layers,
                    "heads": args.heads, "ff": args.ff, "dropout": args.dropout,
                },
            }, os.path.join(args.out, "predictor.pt"))
    return model, params, best


@torch.no_grad()
def score_capture(model, ids, block, batch, device, stride=None):
    stride = stride or max(1, block // 2)
    vocab = model.vocab
    scores = np.full(len(ids), math.log2(vocab + 1), dtype=np.float32)
    starts = list(range(0, max(1, len(ids) - block), stride))
    model.eval()
    for i in range(0, len(starts), batch):
        chunk = starts[i:i + batch]
        x = torch.stack([torch.from_numpy(ids[s:s + block].copy()) for s in chunk]).to(device)
        logits = model(x[:, :-1])
        logp = F.log_softmax(logits, dim=-1)
        tgt = x[:, 1:]
        nll = -logp.gather(-1, tgt.unsqueeze(-1)).squeeze(-1) / LN2
        nll = nll.cpu().numpy()
        for row, s in enumerate(chunk):
            scores[s + 1:s + block] = nll[row]
    return scores


# --------------------------------------------------------------- cli

TRAIN_VOCAB = []


def main(argv=None):
    global TRAIN_VOCAB
    p = argparse.ArgumentParser(prog="train_seq")
    p.add_argument("--capture", help="text capture (time OP ADDR VALUE)")
    p.add_argument("--synth-events", type=int, default=0,
                   help="generate N synthetic events instead of a file")
    p.add_argument("--out", default="out")
    p.add_argument("--block", type=int, default=256)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--d-model", type=int, default=256)
    p.add_argument("--layers", type=int, default=4)
    p.add_argument("--heads", type=int, default=4)
    p.add_argument("--ff", type=int, default=1024)
    p.add_argument("--dropout", type=float, default=0.1)
    p.add_argument("--lr", type=float, default=3e-4)
    p.add_argument("--seed", type=int, default=1337)
    p.add_argument("--limit", type=int, default=0, help="cap events for a smoke run")
    p.add_argument("--device", default="auto")
    args = p.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)

    if args.synth_events:
        events = generate_synthetic(args.synth_events)
    elif args.capture:
        events = load_capture(args.capture)
    else:
        p.error("--capture or --synth-events required")
    if args.limit:
        events = events[:args.limit]
    if len(events) < args.block * 4:
        p.error("capture too short: %d events" % len(events))

    syms = [symbol(r) for r in events]
    TRAIN_VOCAB = sorted(set(syms))
    idx = {s: i for i, s in enumerate(TRAIN_VOCAB)}
    ids = np.array([idx[s] for s in syms], dtype=np.int64)
    print("events=%d symbols=%d vocab=%d" % (len(events), len(syms), len(TRAIN_VOCAB)))

    if args.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(args.device)

    t0 = time.time()
    model, params, best = train_model(ids, args, device)
    seconds = time.time() - t0

    base = ngram_baseline(ids, order=3)
    print("held-out: transformer %.3f bits/event vs 3-gram %.3f" % (best, base))

    print("scoring full capture ...")
    scores = score_capture(model, ids, args.block, args.batch, device)
    with open(os.path.join(args.out, "scores.json"), "w", encoding="utf-8") as fh:
        json.dump({"capture": args.capture, "model": "tinygpt",
                   "val_bits": best, "params": params,
                   "scores": scores.tolist()}, fh)
    with open(os.path.join(args.out, "metrics.json"), "w", encoding="utf-8") as fh:
        json.dump({"events": len(events), "vocab": TRAIN_VOCAB, "val_bits": best,
                   "ngram_bits": base, "params": params, "seconds": seconds,
                   "config": vars(args)}, fh, indent=2)
    print("wrote %s/{predictor.pt,scores.json,metrics.json}" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
