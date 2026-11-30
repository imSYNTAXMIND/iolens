#!/usr/bin/env python3
"""iolens_tui — htop-style terminal viewer for aligned hex I/O captures.

    python iolens_tui.py --a demo/a.log --b demo/b.log
    python iolens_tui.py                 # bundled demo
    python iolens_tui.py --a capA.json --b capB.json

Keys: ←/→ step, space play, d only-differences, g/G first/last, q quit.
"""

from __future__ import annotations

import argparse
import json
import sys

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Header, Static

from iolens import (align, explain, fmt, fmt_addr, normalize, parse_log,
                    popcount, stats)

GLYPH = {"same": "=", "value": "≠", "target": "→", "onlyA": "−", "onlyB": "+"}

KIND_STYLE = {
    "same":   ("#a87a7a", "#161111"),
    "value":  ("#ff6b6b", "#2a0d0d"),
    "target": ("#ff9a76", "#2a140d"),
    "onlyA":  ("#ff3b5c", "#2a0a12"),
    "onlyB":  ("#ffc2c2", "#1a1414"),
}


def load_capture(path):
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as fh:
            blob = json.load(fh)
        return normalize(blob.get("records", []) if isinstance(blob, dict) else blob)
    with open(path, encoding="utf-8") as fh:
        return parse_log(fh.read())


def cell_text(rec, kind, side):
    if rec is None:
        return Text("—", style="#3a2222 italic")
    fg, _ = KIND_STYLE[kind]
    t = Text()
    t.append(rec["op"], style="#8a6b6b")
    t.append(" ")
    t.append(fmt_addr(rec["addr"]), style="#c99999")
    t.append("=", style="#4a2a2a")
    t.append(fmt(rec["value"], rec["width"]), style=fg + " bold")
    t.append("  %0.3f" % rec["t"], style="#6b4a4a")
    t.append("s", style="#4a3232")
    return t


class IOLensApp(App):
    TITLE = "IOLENS"
    SUB_TITLE = "port I/O · MMIO · one step at a time"

    CSS = """
    Screen { background: #050505; color: #e9dcdc; }
    Header { background: #120d0d; color: #ff5c5c; }
    Footer { background: #0b0909; color: #8a6b6b; }
    #main { height: 1fr; }
    #rows {
        width: 63%;
        border: solid #2a1414;
        background: #070505;
    }
    #rows > .datatable--cursor {
        background: #1a0f0f;
        color: #ffffff;
    }
    #rows > .datatable--header {
        background: #120d0d;
        color: #c94a4a;
        text-style: bold;
    }
    #side { width: 37%; padding: 0 1; }
    .card {
        border: solid #2a1414;
        background: #0b0909;
        padding: 0 1;
        margin-bottom: 1;
    }
    .card-title { color: #c94a4a; text-style: bold; }
    #readout { height: 5; }
    #explain-card { height: 1fr; }
    #explain { height: 1fr; color: #c9b4b4; }
    #spark { height: 3; color: #ff5c5c; }
    """

    BINDINGS = [
        Binding("left", "prev", "prev", show=True),
        Binding("right", "next", "next", show=True),
        Binding("space", "play", "play", show=True),
        Binding("d", "toggle_diff", "diff-only", show=True),
        Binding("g", "first", "first", show=False),
        Binding("G", "last", "last", show=False),
        Binding("q", "quit", "quit", show=True),
    ]

    def __init__(self, a_path=None, b_path=None):
        super().__init__()
        self.a_path = a_path
        self.b_path = b_path
        self.name_a = "A"
        self.name_b = "B"
        self.A = []
        self.B = []
        self.rows = []
        self.st = None
        self.only_diff = False
        self.order = []
        self.timer = None

    # ---------------------------------------------------------------- data

    def load(self):
        if self.a_path and self.b_path:
            self.A = load_capture(self.a_path)
            self.B = load_capture(self.b_path)
            self.name_a = self.a_path.rsplit("/", 1)[-1]
            self.name_b = self.b_path.rsplit("/", 1)[-1]
        else:
            base = __file__.rsplit("/", 1)[0]
            self.A = load_capture(base + "/demo/a.log")
            self.B = load_capture(base + "/demo/b.log")
            self.name_a = "demo A · Hello"
            self.name_b = "demo B · Hello!"
        self.rows = align(self.A, self.B)
        self.st = stats(self.rows, self.A, self.B)
        self.order = list(range(len(self.rows)))

    # ------------------------------------------------------------- compose

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="main"):
            yield DataTable(id="rows", cursor_type="row", zebra_stripes=False)
            with Vertical(id="side"):
                with Vertical(classes="card", id="readout"):
                    yield Static("STEP", classes="card-title")
                    yield Static(id="step")
                with Vertical(classes="card"):
                    yield Static("MATH", classes="card-title")
                    yield Static(id="math")
                    yield Static("", id="spark")
                with Vertical(classes="card", id="explain-card"):
                    yield Static("EXPLAIN", classes="card-title")
                    yield Static(id="explain")
        yield Footer()

    def on_mount(self):
        self.load()
        table = self.query_one(DataTable)
        table.add_columns("#", "A", "·", "B")
        self.rebuild()
        self.set_focus(table)

    # -------------------------------------------------------------- render

    def rebuild(self):
        table = self.query_one(DataTable)
        keep = table.cursor_row
        table.clear()
        self.order = [i for i, r in enumerate(self.rows)
                      if not self.only_diff or r["kind"] != "same"]
        for i in self.order:
            r = self.rows[i]
            fg, bg = KIND_STYLE[r["kind"]]
            a = cell_text(r["a"], r["kind"], "a")
            b = cell_text(r["b"], r["kind"], "b")
            mark = Text(GLYPH[r["kind"]], style=fg + " bold")
            table.add_row(
                Text("%02d" % i, style="#5c4444"),
                Text(a.plain, style=fg + " on " + bg),
                mark,
                Text(b.plain, style=fg + " on " + bg),
                height=1,
            )
        if self.order:
            pos = max(0, min(keep, len(self.order) - 1))
            table.move_cursor(row=pos)
        self.refresh_side()

    def current(self):
        table = self.query_one(DataTable)
        if not self.order:
            return 0
        return self.order[min(table.cursor_row, len(self.order) - 1)]

    def refresh_side(self):
        idx = self.current()
        if not self.rows:
            return
        r = self.rows[idx]
        a, b = r["a"], r["b"]
        fg, bg = KIND_STYLE[r["kind"]]

        self.query_one("#step", Static).update(
            Text.assemble(("STEP ", "#8a6b6b"),
                          ("%03d" % idx, "#ff5c5c bold"),
                          (" / %03d" % len(self.rows), "#7a1f1f")))

        bits = popcount(a["value"] ^ b["value"]) if a and b else 0
        st = self.st
        math = Text()
        math.append("kind     ", style="#8a6b6b")
        math.append(r["kind"], style=fg + " bold")
        math.append("\nchanged  ", style="#8a6b6b")
        math.append("%d/%d (%.1f%%)" % (st["changed"], st["total"], st["change_rate"] * 100),
                    style="#ff5c5c")
        math.append("\nhamming  ", style="#8a6b6b")
        math.append("%d bits / %d ops" % (st["hamming_bits"], st["hamming_pairs"]), style="#ff5c5c")
        math.append("\nlevensh  ", style="#8a6b6b")
        math.append(str(st["levenshtein"]), style="#ff5c5c")
        math.append("\nentropy  ", style="#8a6b6b")
        math.append("%.2f / %.2f" % (st["entropy_a"], st["entropy_b"]), style="#ff5c5c")
        math.append("\nxor      ", style="#8a6b6b")
        math.append(fmt(a["value"] ^ b["value"], b["width"]) if a and b else "—",
                    style="#ff9a76")
        math.append("  %d bits" % bits, style="#8a6b6b")
        self.query_one("#math", Static).update(math)

        bars = "▁▂▃▄▅▆▇█"
        data = [popcount(x["a"]["value"] ^ x["b"]["value"])
                if x["kind"] == "value" else (0 if x["kind"] == "same" else 1)
                for x in self.rows]
        mx = max(data) or 1
        line = "".join(bars[min(7, int(v / mx * 7))] for v in data)
        self.query_one("#spark", Static).update(Text(line, style="#ff5c5c"))

        self.query_one("#explain", Static).update(explain(r, idx))

    # --------------------------------------------------------------- events

    def on_data_table_row_highlighted(self, event):
        self.refresh_side()

    # --------------------------------------------------------------- actions

    def action_prev(self):
        self.query_one(DataTable).action_cursor_up()

    def action_next(self):
        self.query_one(DataTable).action_cursor_down()

    def action_first(self):
        self.query_one(DataTable).move_cursor(row=0)

    def action_last(self):
        self.query_one(DataTable).move_cursor(row=max(0, len(self.order) - 1))

    def action_toggle_diff(self):
        self.only_diff = not self.only_diff
        self.rebuild()

    def action_play(self):
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
            self.sub_title = "paused"
            return

        def tick():
            table = self.query_one(DataTable)
            if table.cursor_row >= len(self.order) - 1:
                self.action_play()
                return
            table.action_cursor_down()

        self.sub_title = "playing"
        self.timer = self.set_interval(0.8, tick)


def main(argv=None):
    p = argparse.ArgumentParser(prog="iolens_tui")
    p.add_argument("--a")
    p.add_argument("--b")
    args = p.parse_args(argv)
    if bool(args.a) != bool(args.b):
        p.error("--a and --b must be given together")
    IOLensApp(args.a, args.b).run()


if __name__ == "__main__":
    sys.exit(main())
