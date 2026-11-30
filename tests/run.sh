#!/usr/bin/env bash
# I/O Lens regression tests: JS syntax, demo alignment, Python/JS parity.
set -u
cd "$(dirname "$0")/.."

fails=0
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); }

node --check app.js >/dev/null 2>&1 && pass "app.js syntax" || fail "app.js syntax"
node --check demo.js >/dev/null 2>&1 && pass "demo.js syntax" || fail "demo.js syntax"
python3 -m py_compile iolens.py >/dev/null 2>&1 && pass "iolens.py syntax" || fail "iolens.py syntax"

# JS alignment must find exactly the six intended differences.
if node - <<'EOF' >/dev/null 2>&1
const L = require("./app.js");
require("./demo.js");
const d = globalThis.IOLENS_DEMO;
const st = L.stats(L.align(d.A, d.B), d.A, d.B);
const c = st.counts;
process.exit(
  c.same === 13 && c.value === 3 && c.target === 1 &&
  c.onlyA === 1 && c.onlyB === 1 &&
  st.hammingBits === 4 && st.levenshtein === 5 ? 0 : 1
);
EOF
then
    pass "JS alignment: 6 differences, Hamming 4, Levenshtein 5"
else
    fail "JS alignment counts"
fi

# Python CLI must compute the same counts.
out=$(python3 iolens.py diff demo/a.json demo/b.json 2>&1)
if printf '%s' "$out" | grep -q 'same=13 value=3 target=1 onlyA=1 onlyB=1'; then
    pass "Python diff counts match"
else
    fail "Python diff counts"
fi
if printf '%s' "$out" | grep -q 'hamming 4 bits / 16 pairs  levenshtein 5'; then
    pass "Python math matches"
else
    fail "Python math"
fi

# parse -> JSON -> normalize round trip
if python3 - <<'EOF' >/dev/null 2>&1
import json, subprocess
out = subprocess.run(
    ["python3", "iolens.py", "parse", "demo/a.log"],
    capture_output=True, text=True, check=True,
).stdout
recs = json.loads(out)["records"]
assert len(recs) == 18, len(recs)
assert recs[0] == {"t": 0.0, "op": "OUT", "addr": "0x3f8", "value": 0, "width": 1}, recs[0]
assert recs[14]["width"] == 4 and recs[14]["value"] == 0x20, recs[14]
EOF
then
    pass "parse round trip"
else
    fail "parse round trip"
fi

# cortex: injected anomaly must reach the top windows after warmup
if python3 cortex.py gen "$tmp/long.log" --events 20000 --anomaly-at 0.6 >/dev/null 2>&1; then
    out=$(python3 cortex.py scan "$tmp/long.log" --top 3 --optimize 2>&1)
    first=$(printf '%s\n' "$out" | sed -n '2p')
    if printf '%s' "$first" | grep -q '0x2f8'; then
        pass "cortex ranks injected 0x2F8 burst first"
    else
        fail "cortex anomaly ranking ($first)"
    fi
    if printf '%s' "$out" | grep -q 'held-out surprisal'; then
        pass "cortex optimizer runs"
    else
        fail "cortex optimizer"
    fi
else
    fail "cortex gen"
fi

echo
if [ "$fails" -eq 0 ]; then
    echo "all tests passed"
else
    echo "$fails test(s) failed"
    exit 1
fi
