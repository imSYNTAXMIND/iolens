/*
 * I/O Lens — align two hex port/MMIO captures, classify every byte, and
 * explain the differences one step at a time.
 *
 * Pure ES5-ish JS, no dependencies. Loads in the browser or Node
 * (require('./app.js') exposes globalThis.IOLens for tests).
 */
(function (root) {
  "use strict";

  /* ---------------------------------------------------------------- parsing */

  var LINE_RE = /^\s*([0-9]*\.?[0-9]+)\s+([A-Za-z_]+)\s+(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)\s*$/;

  function parseValue(hex) {
    return parseInt(hex.slice(2), 16) >>> 0;
  }

  function hexDigits(hex) {
    return Math.max(1, Math.ceil((hex.length - 2) / 2));
  }

  function parseLine(line) {
    var s = line.replace(/#.*$/, "").trim();
    if (!s) return null;
    var m = LINE_RE.exec(s);
    if (!m) return null;
    var addr = m[3].toLowerCase();
    return {
      t: parseFloat(m[1]),
      op: m[2].toUpperCase(),
      addr: addr,
      value: parseValue(m[4]),
      width: hexDigits(m[4])
    };
  }

  function parseLog(text) {
    return text.split(/\r?\n/).map(parseLine).filter(Boolean);
  }

  function normalizeRecords(arr) {
    return (arr || []).map(function (r) {
      var value = typeof r.value === "string" ? parseValue(r.value) : (r.value >>> 0);
      var width = r.width || hexDigits("0x" + value.toString(16));
      return {
        t: typeof r.t === "number" ? r.t : parseFloat(r.t) || 0,
        op: String(r.op || "?").toUpperCase(),
        addr: String(r.addr || "0x0").toLowerCase(),
        value: value,
        width: width
      };
    });
  }

  /* -------------------------------------------------------------- alignment */

  function keyOf(r) {
    return r.op + "|" + r.addr + "|" + r.width;
  }

  function classify(a, b) {
    if (!a && !b) return "same";
    if (!a) return "onlyB";
    if (!b) return "onlyA";
    if (keyOf(a) === keyOf(b)) return a.value === b.value ? "same" : "value";
    return "target";
  }

  /* Weighted Needleman-Wunsch: identical key+value scores best, same key
   * with a different value still aligns, a different key is penalised hard
   * so an inserted record becomes a gap instead of shifting the stream. */
  function align(A, B) {
    var n = A.length, m = B.length, i, j, GAP = -1;
    var dp = [], bt = [];
    for (i = 0; i <= n; i++) {
      dp.push(new Array(m + 1));
      bt.push(new Array(m + 1));
      dp[i][0] = GAP * i;
      bt[i][0] = 1;
    }
    for (j = 0; j <= m; j++) {
      dp[0][j] = GAP * j;
      bt[0][j] = 2;
    }
    for (i = 1; i <= n; i++) {
      for (j = 1; j <= m; j++) {
        var s;
        if (keyOf(A[i - 1]) === keyOf(B[j - 1])) {
          s = A[i - 1].value === B[j - 1].value ? 4 : 2;
        } else {
          s = -4;
        }
        var diag = dp[i - 1][j - 1] + s;
        var up = dp[i - 1][j] + GAP;
        var left = dp[i][j - 1] + GAP;
        if (diag >= up && diag >= left) {
          dp[i][j] = diag;
          bt[i][j] = 0;
        } else if (up >= left) {
          dp[i][j] = up;
          bt[i][j] = 1;
        } else {
          dp[i][j] = left;
          bt[i][j] = 2;
        }
      }
    }

    var out = [];
    i = n;
    j = m;
    while (i > 0 || j > 0) {
      if (i > 0 && j > 0 && bt[i][j] === 0) {
        out.push({ a: A[i - 1], b: B[j - 1], kind: classify(A[i - 1], B[j - 1]) });
        i--;
        j--;
      } else if (i > 0 && (j === 0 || bt[i][j] === 1)) {
        out.push({ a: A[i - 1], b: null, kind: "onlyA" });
        i--;
      } else {
        out.push({ a: null, b: B[j - 1], kind: "onlyB" });
        j--;
      }
    }
    out.reverse();
    return mergeRetargets(out);
  }

  /* Adjacent delete+insert with the same op and width is a retarget
   * (same operation, different address), not an unrelated pair. */
  function mergeRetargets(rows) {
    var out = [];
    for (var i = 0; i < rows.length; i++) {
      var cur = rows[i], next = rows[i + 1];
      if (next && cur.kind === "onlyA" && next.kind === "onlyB" &&
          cur.a.op === next.b.op && cur.a.width === next.b.width) {
        out.push({ a: cur.a, b: next.b, kind: "target" });
        i++;
      } else if (next && cur.kind === "onlyB" && next.kind === "onlyA" &&
          cur.b.op === next.a.op && cur.b.width === next.a.width) {
        out.push({ a: next.a, b: cur.b, kind: "target" });
        i++;
      } else {
        out.push(cur);
      }
    }
    return out;
  }

  /* ------------------------------------------------------------------- math */

  function popcount(x) {
    x = x >>> 0;
    var c = 0;
    while (x) { x &= x - 1; c++; }
    return c;
  }

  function hamming(rows) {
    var bits = 0, pairs = 0;
    rows.forEach(function (r) {
      if (r.a && r.b && keyOf(r.a) === keyOf(r.b)) {
        bits += popcount(r.a.value ^ r.b.value);
        pairs++;
      }
    });
    return { bits: bits, pairs: pairs };
  }

  function levenshtein(xs, ys) {
    var n = xs.length, m = ys.length, i, j;
    var prev = new Array(m + 1), cur = new Array(m + 1);
    for (j = 0; j <= m; j++) prev[j] = j;
    for (i = 1; i <= n; i++) {
      cur[0] = i;
      for (j = 1; j <= m; j++) {
        var cost = xs[i - 1] === ys[j - 1] ? 0 : 1;
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost);
      }
      var tmp = prev; prev = cur; cur = tmp;
    }
    return prev[m];
  }

  function entropy(records) {
    if (!records.length) return 0;
    var counts = {}, total = records.length, h = 0;
    records.forEach(function (r) { counts[r.value] = (counts[r.value] || 0) + 1; });
    Object.keys(counts).forEach(function (k) {
      var p = counts[k] / total;
      h -= p * Math.log2(p);
    });
    return h;
  }

  function stats(rows, A, B) {
    var counts = { same: 0, value: 0, target: 0, onlyA: 0, onlyB: 0 };
    rows.forEach(function (r) { counts[r.kind]++; });
    var changed = counts.value + counts.target + counts.onlyA + counts.onlyB;
    var h = hamming(rows);
    return {
      counts: counts,
      total: rows.length,
      changed: changed,
      changeRate: rows.length ? changed / rows.length : 0,
      hammingBits: h.bits,
      hammingPairs: h.pairs,
      levenshtein: levenshtein(
        A.map(function (r) { return r.value; }),
        B.map(function (r) { return r.value; })
      ),
      entropyA: entropy(A),
      entropyB: entropy(B),
      addresses: new Set(A.concat(B).map(function (r) { return r.addr; })).size,
      recordsA: A.length,
      recordsB: B.length
    };
  }

  /* -------------------------------------------------------------- narration */

  function fmt(value, width) {
    var digits = Math.max(2, (width || 1) * 2);
    return "0x" + (value >>> 0).toString(16).toUpperCase().padStart(digits, "0");
  }

  function fmtAddr(addr) {
    return /^0x/i.test(addr) ? "0x" + addr.slice(2).toUpperCase() : String(addr).toUpperCase();
  }

  function describe(op, addr, value, width) {
    var dir = op.charAt(op.length - 1) === "R" ? "read" : "write";
    return op + " " + fmtAddr(addr) + " " + dir + " " + fmt(value, width);
  }

  function explain(row, index) {
    var a = row.a, b = row.b, k = row.kind;
    if (k === "same") {
      return "Step " + index + ": " + describe(a.op, a.addr, a.value, a.width) +
        " in both captures. No difference — the colors stay green.";
    }
    if (k === "value") {
      var x = (a.value ^ b.value) >>> 0;
      var bits = popcount(x);
      return "Step " + index + ": same operation on " + fmtAddr(a.addr) +
        ", but the value differs. A = " + fmt(a.value, a.width) +
        ", B = " + fmt(b.value, b.width) + ". XOR = " + fmt(x, b.width) +
        ", " + bits + " bit" + (bits === 1 ? "" : "s") + " changed (" +
        (a.value > b.value ? "B is lower by " + (a.value - b.value) : "B is higher by " + (b.value - a.value)) +
        "). Amber = same target, different payload.";
    }
    if (k === "target") {
      return "Step " + index + ": the operation is retargeted. A = " +
        describe(a.op, a.addr, a.value, a.width) + "; B = " +
        describe(b.op, b.addr, b.value, b.width) + ". Orange = same kind of access, different address.";
    }
    if (k === "onlyA") {
      return "Step " + index + ": present only in capture A: " +
        describe(a.op, a.addr, a.value, a.width) + ". Red = dropped in B.";
    }
    return "Step " + index + ": present only in capture B: " +
      describe(b.op, b.addr, b.value, b.width) + ". Blue = new in B.";
  }

  /* Prompt handed to an LLM for the current step. */
  function buildPrompt(rows, index, st, nameA, nameB) {
    var lo = Math.max(0, index - 3), hi = Math.min(rows.length - 1, index + 3);
    var ctx = rows.slice(lo, hi + 1).map(function (r, k) {
      var i = lo + k;
      var mark = i === index ? ">>" : "  ";
      var aa = r.a ? describe(r.a.op, r.a.addr, r.a.value, r.a.width) : "—";
      var bb = r.b ? describe(r.b.op, r.b.addr, r.b.value, r.b.width) : "—";
      return mark + " [" + i + "] " + r.kind + " | A: " + aa + " | B: " + bb;
    }).join("\n");
    return [
      "Two hexadecimal I/O captures are aligned below.",
      "A = " + nameA + " (" + st.recordsA + " records), B = " + nameB + " (" + st.recordsB + " records).",
      "Legend: green=same, amber=value change, orange=retargeted address,",
      "red=only in A, blue=only in B.",
      "",
      "Stats: changed " + st.changed + "/" + st.total + " (" + (st.changeRate * 100).toFixed(1) + "%), " +
        "Hamming " + st.hammingBits + " bits over " + st.hammingPairs + " comparable ops, " +
        "Levenshtein " + st.levenshtein + ", entropy A " + st.entropyA.toFixed(2) +
        " / B " + st.entropyB.toFixed(2) + ".",
      "",
      "Window around step " + index + ":",
      ctx,
      "",
      "Question: explain the current step and what the difference implies about the device or driver behavior."
    ].join("\n");
  }

  var api = {
    parseLine: parseLine,
    parseLog: parseLog,
    normalizeRecords: normalizeRecords,
    keyOf: keyOf,
    classify: classify,
    align: align,
    popcount: popcount,
    hamming: hamming,
    levenshtein: levenshtein,
    entropy: entropy,
    stats: stats,
    explain: explain,
    buildPrompt: buildPrompt,
    fmt: fmt,
    fmtAddr: fmtAddr
  };

  root.IOLens = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  /* -------------------------------------------------------------------- UI */

  var state = {
    A: [], B: [], rows: [], st: null,
    idx: 0, onlyDiff: false, timer: null,
    nameA: "A", nameB: "B"
  };

  function $(id) { return document.getElementById(id); }

  function load(A, B, nameA, nameB) {
    state.A = normalizeRecords(A);
    state.B = normalizeRecords(B);
    state.nameA = nameA || "A";
    state.nameB = nameB || "B";
    state.rows = align(state.A, state.B);
    state.st = stats(state.rows, state.A, state.B);
    state.idx = firstChange();
    renderAll();
  }

  function firstChange() {
    for (var i = 0; i < state.rows.length; i++) if (state.rows[i].kind !== "same") return i;
    return 0;
  }

  function visible() {
    if (!state.onlyDiff) return state.rows.map(function (r, i) { return i; });
    return state.rows.map(function (r, i) { return i; }).filter(function (i) {
      return state.rows[i].kind !== "same";
    });
  }

  function renderAll() {
    $("nameA").textContent = state.nameA;
    $("nameB").textContent = state.nameB;
    renderTimeline();
    renderRows();
    renderStats();
    renderDetail();
  }

  function renderTimeline() {
    var tl = $("timeline");
    tl.textContent = "";
    state.rows.forEach(function (r, i) {
      var d = document.createElement("div");
      d.className = "tick " + r.kind + (i === state.idx ? " cur" : "");
      d.title = "step " + i + " · " + r.kind;
      d.addEventListener("click", function () { select(i, true); });
      tl.appendChild(d);
    });
  }

  function cell(r, kind, side) {
    var cls = "cell " + kind + " " + side;
    if (!r) return '<div class="' + cls + ' empty">—</div>';
    return '<div class="' + cls + '">' +
      '<span class="op">' + r.op + '</span>' +
      '<span class="addr">' + fmtAddr(r.addr) + '</span>' +
      '<span class="sep">=</span>' +
      '<span class="val">' + fmt(r.value, r.width) + '</span>' +
      '<span class="t">' + r.t.toFixed(3) + 's</span>' +
      '</div>';
  }

  function renderRows() {
    var box = $("rows");
    box.textContent = "";
    var vis = visible();
    if (!vis.length) {
      var empty = document.createElement("div");
      empty.className = "empty-msg";
      empty.textContent = "No rows to show.";
      box.appendChild(empty);
    }
    vis.forEach(function (i) {
      var r = state.rows[i];
      var row = document.createElement("div");
      row.className = "row " + r.kind + (i === state.idx ? " cur" : "");
      row.dataset.i = i;
      row.innerHTML = cell(r.a, r.kind, "a") +
        '<div class="idx">' + i + '</div>' +
        cell(r.b, r.kind, "b");
      row.addEventListener("click", function () { select(i, true); });
      box.appendChild(row);
    });
  }

  function renderStats() {
    var s = state.st;
    var rows = [
      ["records", s.recordsA + " / " + s.recordsB],
      ["changed", s.changed + " / " + s.total + " (" + (s.changeRate * 100).toFixed(1) + "%)"],
      ["same", s.counts.same],
      ["value Δ", s.counts.value],
      ["retarget", s.counts.target],
      ["only A", s.counts.onlyA],
      ["only B", s.counts.onlyB],
      ["Hamming", s.hammingBits + " bits"],
      ["Levenshtein", s.levenshtein],
      ["entropy", s.entropyA.toFixed(2) + " / " + s.entropyB.toFixed(2)],
      ["addresses", s.addresses]
    ];
    $("stats").innerHTML = rows.map(function (r) {
      return '<div class="stat"><span>' + r[0] + '</span><b>' + r[1] + '</b></div>';
    }).join("");
  }

  function renderDetail() {
    var r = state.rows[state.idx];
    var box = $("detail");
    if (!r) { box.textContent = "—"; return; }
    var a = r.a, b = r.b;
    var bits = a && b ? popcount(a.value ^ b.value) : 0;
    box.innerHTML =
      '<div class="badge ' + r.kind + '">' + r.kind + '</div>' +
      '<div class="kv"><span>A</span><b>' + (a ? describe(a.op, a.addr, a.value, a.width) : "—") + '</b></div>' +
      '<div class="kv"><span>B</span><b>' + (b ? describe(b.op, b.addr, b.value, b.width) : "—") + '</b></div>' +
      '<div class="kv"><span>XOR</span><b>' + (a && b ? fmt(a.value ^ b.value, b.width) + " · " + bits + " bits" : "—") + '</b></div>' +
      '<div class="kv"><span>time</span><b>' + (a ? a.t.toFixed(3) : "—") + 's / ' + (b ? b.t.toFixed(3) : "—") + 's</b></div>';
    $("explain").textContent = explain(r, state.idx);
    $("pos").textContent = (state.rows.length ? state.idx + 1 : 0) + " / " + state.rows.length;
    var stepNum = $("stepNum"), stepTotal = $("stepTotal");
    if (stepNum) stepNum.textContent = String(state.idx).padStart(3, "0");
    if (stepTotal) stepTotal.textContent = "/ " + String(state.rows.length).padStart(3, "0");
  }

  function ensureVisible(i) {
    var row = document.querySelector('.row[data-i="' + i + '"]');
    if (row) row.scrollIntoView({ block: "nearest" });
  }

  function select(i, scroll) {
    if (!state.rows.length) return;
    state.idx = Math.max(0, Math.min(state.rows.length - 1, i));
    renderTimeline();
    renderRows();
    renderDetail();
    if (scroll) ensureVisible(state.idx);
  }

  function step(delta) {
    var vis = visible();
    if (!vis.length) return;
    var pos = vis.indexOf(state.idx);
    if (pos === -1) pos = 0;
    pos = Math.max(0, Math.min(vis.length - 1, pos + delta));
    select(vis[pos], true);
  }

  function play() {
    if (state.timer) { stop(); return; }
    $("play").textContent = "⏸";
    state.timer = setInterval(function () {
      var vis = visible();
      if (vis.indexOf(state.idx) >= vis.length - 1) stop();
      else step(1);
    }, 700);
  }

  function stop() {
    clearInterval(state.timer);
    state.timer = null;
    $("play").textContent = "▶";
  }

  function readFiles(input, key) {
    var f = input.files && input.files[0];
    if (!f) return;
    var fr = new FileReader();
    fr.onload = function () {
      var data = JSON.parse(fr.result);
      var recs = Array.isArray(data) ? data : data.records;
      if (key === "A") load(recs, state.B, f.name.replace(/\.json$/i, ""), state.nameB);
      else load(state.A, recs, state.nameA, f.name.replace(/\.json$/i, ""));
    };
    fr.readAsText(f);
  }

  function init() {
    $("fileA").addEventListener("change", function () { readFiles(this, "A"); });
    $("fileB").addEventListener("change", function () { readFiles(this, "B"); });
    $("prev").addEventListener("click", function () { stop(); step(-1); });
    $("next").addEventListener("click", function () { stop(); step(1); });
    $("play").addEventListener("click", play);
    $("onlyDiff").addEventListener("change", function () {
      state.onlyDiff = this.checked;
      renderRows();
      ensureVisible(state.idx);
    });
    $("togglePaste").addEventListener("click", function () {
      var p = $("pastePanel");
      p.hidden = !p.hidden;
    });
    $("parsePaste").addEventListener("click", function () {
      var a = parseLog($("pasteA").value);
      var b = parseLog($("pasteB").value);
      load(a, b, "pasted A", "pasted B");
      $("pastePanel").hidden = true;
    });
    $("btnExplain").addEventListener("click", function () {
      $("explain").textContent = explain(state.rows[state.idx], state.idx);
    });
    $("btnAll").addEventListener("click", function () {
      $("explain").textContent = state.rows.map(function (r, i) {
        return explain(r, i);
      }).join("\n");
    });
    $("btnPrompt").addEventListener("click", function () {
      var box = $("promptBox");
      box.value = buildPrompt(state.rows, state.idx, state.st, state.nameA, state.nameB);
      box.hidden = false;
      box.focus();
      box.select();
    });
    document.addEventListener("keydown", function (e) {
      if (e.target && /INPUT|TEXTAREA/.test(e.target.tagName)) return;
      if (e.key === "ArrowRight") { stop(); step(1); }
      else if (e.key === "ArrowLeft") { stop(); step(-1); }
      else if (e.key === " ") { e.preventDefault(); play(); }
    });

    var demo = root.IOLENS_DEMO;
    if (demo) load(demo.A, demo.B, "demo A · Hello", "demo B · Hello!");
    else load([], [], "A", "B");
    var step = parseInt(new URLSearchParams(location.search).get("step"), 10);
    if (!isNaN(step)) select(step, true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
