# Case study: finding one burst in 200k events

This is the ranking path `cortex.py` takes on a long capture. It is a
synthetic capture, stated plainly: the point is the method and the measured
cost, not a claim about a real device.

## Capture

```sh
python3 cortex.py gen long.log --events 200000 --anomaly-at 0.62
```

- 200,601 events over 2,000 s (~5.6 MB of text)
- a normal stream with a repeating device cycle and 15% jitter
- one injected anomaly: 400 writes to a new address `0x2F8`

## Scan

```sh
python3 cortex.py scan long.log --top 5 --optimize --prompt report.txt
```

Measured on the laptop (i7-1165G7, no GPU): **1.9 s** for the scan *and*
the four-order model selection, about 105k events/s.

```text
 1  t=1240.173..1240.590  score=17.25  z[max=+4.08 p95=-11.38 kl=+23.68]  OUT:0x2f8×237
 2  t=1239.080..1240.172  score=15.19  z[max=+5.77 p95=-4.30  kl=+14.22]  OUT:0x2f8×163
 3  t=1240.045..1240.300  score= 5.52  z[max=-15.97 p95=-11.86 kl=+26.81] OUT:0x2f8×256

order  held-out surprisal (bits/event, lower is better)
  4    1.1297
  3    1.1924
  2    1.3948
  1    1.7590
```

## Why four features

The obvious score — mean surprisal — **fails here**. The first `0x2F8` is
surprising; the next 399 are highly predictable, so the burst's mean
surprisal is low (`p95` is *negative* in the top window). Ranking by mean
would miss the anomaly entirely.

The window score combines:

- `max` surprisal: first sighting of something
- `p95`: sustained surprise
- **novelty**: a symbol never seen before
- **KL divergence**: this window's symbol distribution vs the global one

Overlapping windows are suppressed, and windows before `--warmup` are
excluded so the cold start does not win.

## Honest limits

- This is a **ranker/predictor**, not an intrusion detector. On the labeled
  NGIDS-DS syscall corpus, next-event surprisal scored **AUC 0.47** against
  the intrusion label; we published that negative result in
  [`cortex.py`](../cortex.py) and the README rather than claim detection.
- The capture is synthetic. On a real device the alphabet, burst shape, and
  noise floor change; re-run `--optimize` and inspect the top windows.
- Ranking finds candidates. Verification is separate: replay the claim,
  compare A/B captures, or check it against hardware.
