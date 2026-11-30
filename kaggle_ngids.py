#!/usr/bin/env python3
"""kaggle_ngids — download/convert the NGIDS-DS syscall stream.

Dataset: airmasterstrong/chronological-ngids-ds-syscalls-and-intrusion
Format:  TSV, header `syscall<TAB>intrusion`, syscall ids 0..345, label 0/1.

The Kaggle API serves public datasets anonymously, so no token is needed
for this one.  Output is two NumPy arrays plus metadata, which keeps 76 M
events at ~380 MB instead of ~800 MB of text.

    python kaggle_ngids.py download --dest kaggle/ngids
    python kaggle_ngids.py convert --src kaggle/ngids --out data --limit 3000000
"""

import argparse
import glob
import json
import os
import subprocess
import sys

import numpy as np

REF = "airmasterstrong/chronological-ngids-ds-syscalls-and-intrusion"
URL = "https://www.kaggle.com/api/v1/datasets/download/" + REF


def download(dest):
    os.makedirs(dest, exist_ok=True)
    zip_path = os.path.join(dest, "ngids.zip")
    if not os.path.exists(zip_path):
        print("downloading", URL)
        subprocess.run(["curl", "-sSL", "-o", zip_path, URL], check=True)
    subprocess.run(["unzip", "-o", "-q", zip_path, "-d", dest], check=True)
    return sorted(glob.glob(os.path.join(dest, "*.txt")))


def convert(src, out, limit):
    files = sorted(glob.glob(os.path.join(src, "*.txt")))
    if not files:
        sys.exit("no .txt files under %s" % src)
    ids, labels = [], []
    total = 0
    skipped = 0
    for path in files:
        print("reading", os.path.basename(path))
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            header = fh.readline()
            if not header.lower().startswith("syscall"):
                skipped += 1
                continue
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) != 2:
                    skipped += 1
                    continue
                try:
                    sid = int(parts[0])
                    lab = int(parts[1])
                except ValueError:
                    skipped += 1
                    continue
                ids.append(sid)
                labels.append(lab)
                total += 1
                if limit and total >= limit:
                    break
        if limit and total >= limit:
            break
    arr = np.asarray(ids, dtype=np.int32)
    lab = np.asarray(labels, dtype=np.uint8)
    os.makedirs(out, exist_ok=True)
    np.save(os.path.join(out, "ngids_ids.npy"), arr)
    np.save(os.path.join(out, "ngids_labels.npy"), lab)
    meta = {
        "source": REF,
        "events": int(arr.size),
        "anomalies": int(lab.sum()),
        "base_rate": float(lab.mean()) if arr.size else 0.0,
        "syscalls": int(len(np.unique(arr))),
        "skipped_lines": skipped,
        "files": [os.path.basename(f) for f in files],
    }
    with open(os.path.join(out, "ngids_meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(json.dumps(meta, indent=2))
    return 0


def main():
    p = argparse.ArgumentParser(prog="kaggle_ngids")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("download")
    d.add_argument("--dest", default="kaggle/ngids")
    c = sub.add_parser("convert")
    c.add_argument("--src", default="kaggle/ngids")
    c.add_argument("--out", default="data")
    c.add_argument("--limit", type=int, default=0)
    args = p.parse_args()
    if args.cmd == "download":
        print("\n".join(download(args.dest)))
        return 0
    return convert(args.src, args.out, args.limit)


if __name__ == "__main__":
    sys.exit(main())
