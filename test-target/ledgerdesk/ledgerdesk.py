#!/usr/bin/env python3
"""LedgerDesk 2006: a wide accounting register painted on one Tk canvas."""
import argparse
import json
import random
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font

W, H = 1180, 720
LEFT, TOP, RIGHT, BOTTOM = 24, 168, 1136, 636
ROW = 26
VISIBLE = (BOTTOM - TOP) // ROW
COLUMNS = [
    ("id", "Entry reference", 150), ("date", "Posted", 110),
    ("vendor", "Payee", 215), ("description", "Description", 260),
    ("account", "Account", 160), ("department", "Department", 150),
    ("net", "Net (USD)", 125), ("tax", "Tax (USD)", 125),
    ("total", "Total (USD)", 130), ("status", "Status", 125),
    ("invoice", "Invoice", 160), ("due", "Due date", 110),
    ("method", "Payment method", 165), ("memo", "Memo", 300),
]
WIDTH = sum(c[2] for c in COLUMNS)
VIEW_WIDTH = RIGHT - LEFT - 48


def data_path():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "ledgerdesk.seed.json"


class LedgerDesk:
    def __init__(self, root, records, fast=False):
        self.root, self.records, self.fast = root, records, fast
        self.start, self.offset, self.selected = 0, 0, None
        self.detail, self.tab, self.busy = None, "Entry", False
        self.buttons, self.drag_axis = [], None
        root.title("LedgerDesk 2006 - General Ledger")
        root.geometry(f"{W}x{H}")
        root.resizable(False, False)
        self.f = font.Font(root, family="Segoe UI", size=9)
        self.bold = font.Font(root, family="Segoe UI", size=9, weight="bold")
        self.heading = font.Font(root, family="Georgia", size=23, weight="bold")
        self.c = tk.Canvas(root, width=W, height=H, highlightthickness=0, bg="#eeeae1")
        self.c.pack()
        self.c.bind("<Button-1>", self.click)
        self.c.bind("<Double-Button-1>", self.open_row)
        self.c.bind("<B1-Motion>", self.drag)
        self.c.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag_axis", None))
        self.c.bind("<MouseWheel>", self.wheel)
        root.bind("<Key>", self.key)
        self.draw()
        self.c.focus_set()

    def text(self, x, y, value, bold=False, color="#283a3b", **kw):
        self.c.create_text(x, y, text=str(value), anchor="w", fill=color,
                           font=self.bold if bold else self.f, **kw)

    def rect(self, x, y, w, h, fill, outline=""):
        self.c.create_rectangle(x, y, x + w, y + h, fill=fill, outline=outline)

    def button(self, x, y, w, label, action):
        self.rect(x, y, w, 30, "#ffffff", "#aaa99e")
        self.text(x + 10, y + 15, label, True)
        self.buttons.append((x, y, w, 30, action))

    def clipped(self, x, y, value, width):
        value = str(value)
        while value and self.f.measure(value) > width - 16:
            value = value[:-1]
        self.text(x + 8, y, value)

    def draw(self):
        c = self.c
        c.delete("all")
        self.buttons = []
        self.rect(0, 0, W, 78, "#234c49")
        c.create_text(24, 30, text="LedgerDesk", anchor="w", fill="#ffffff", font=self.heading)
        self.text(26, 59, "ACCOUNTING OFFICE  /  GENERAL LEDGER", color="#cce0d8")
        self.text(24, 104, "Posting register", True)
        self.text(170, 104, "All departments  |  Financial year 2025  |  USD")
        self.button(864, 89, 112, "Open entry", self.open_selected)
        self.button(988, 89, 148, "First row", lambda: self.move(-len(self.records)))
        self.rect(LEFT, TOP - ROW, RIGHT - LEFT, ROW, "#d9dfd9")
        self.text(LEFT + 8, TOP - ROW // 2, "Row", True)
        x = LEFT + 48 - self.offset
        for key, label, width in COLUMNS:
            if x >= LEFT + 48 and x + width <= RIGHT:
                self.text(x + 8, TOP - ROW // 2, label, True)
            x += width
        for slot, record in enumerate(self.records[self.start:self.start + VISIBLE]):
            index, y = self.start + slot, TOP + slot * ROW
            bg = "#d2e8e0" if self.selected == index else ("#ffffff" if slot % 2 == 0 else "#f5f4ee")
            self.rect(LEFT, y, RIGHT - LEFT, ROW, bg)
            self.text(LEFT + 8, y + ROW // 2, index + 1)
            x = LEFT + 48 - self.offset
            for key, label, width in COLUMNS:
                if x >= LEFT + 48 and x + width <= RIGHT:
                    self.clipped(x, y + ROW // 2, record[key], width)
                    c.create_line(x + width, y, x + width, y + ROW, fill="#e5e5db")
                x += width
        end = min(self.start + VISIBLE, len(self.records))
        self.text(24, 695, f"Rows {self.start + 1}-{end} of {len(self.records)}   |   Double-click for full entry")
        self.text(705, 695, "Wheel: rows  |  Shift+wheel: columns  |  PgDn / PgUp")
        self.rect(LEFT, 646, RIGHT - LEFT, 16, "#d6d4ca")
        thumb = (RIGHT - LEFT) * VIEW_WIDTH / WIDTH
        tx = LEFT + (RIGHT - LEFT - thumb) * self.offset / max(1, WIDTH - VIEW_WIDTH)
        self.rect(tx, 647, thumb, 14, "#819b91")
        self.rect(RIGHT + 4, TOP, 16, BOTTOM - TOP, "#d6d4ca")
        vh = max(26, (BOTTOM - TOP) * VISIBLE / len(self.records))
        vy = TOP + (BOTTOM - TOP - vh) * self.start / max(1, len(self.records) - VISIBLE)
        self.rect(RIGHT + 5, vy, 14, vh, "#819b91")
        if self.detail is not None:
            self.draw_detail()
        if self.busy:
            self.rect(420, 310, 340, 72, "#fff4cb", "#a89255")
            self.text(449, 345, "Loading register...", True)

    def draw_detail(self):
        r = self.records[self.detail]
        self.rect(190, 125, 800, 480, "#faf9f4", "#234c49")
        self.rect(190, 125, 800, 45, "#234c49")
        self.text(214, 147, f"Entry {r['id']}", True, color="#ffffff")
        self.buttons = []
        for i, tab in enumerate(("Entry", "Payment")):
            self.button(214 + i * 145, 186, 130, f"[ {tab} ]" if tab == self.tab else tab,
                        lambda t=tab: self.change_tab(t))
        keys = (["id", "date", "vendor", "description", "account", "department", "net", "tax", "total"]
                if self.tab == "Entry" else ["status", "invoice", "due", "method", "memo"])
        labels = {key: label for key, label, _ in COLUMNS}
        for i, key in enumerate(keys):
            self.text(218, 247 + i * 30, labels[key], True)
            self.text(395, 247 + i * 30, r[key], width=560)
        self.button(822, 555, 140, "Back to register", self.close_detail)

    def change_tab(self, tab):
        self.tab = tab
        self.draw()

    def close_detail(self):
        self.detail = None
        self.draw()

    def open_selected(self):
        if self.selected is not None:
            self.detail, self.tab = self.selected, "Entry"
            self.draw()

    def open_row(self, e):
        if not self.busy and self.detail is None and LEFT <= e.x < RIGHT and TOP <= e.y < BOTTOM:
            index = self.start + (e.y - TOP) // ROW
            if index < len(self.records):
                self.selected = index
                self.open_selected()

    def click(self, e):
        self.c.focus_set()
        if self.busy:
            return
        for x, y, w, h, action in self.buttons:
            if x <= e.x < x + w and y <= e.y < y + h:
                action()
                return
        if self.detail is not None:
            return
        if LEFT <= e.x <= RIGHT and 646 <= e.y <= 662:
            self.drag_axis = "x"
            self.drag(e)
        elif RIGHT + 4 <= e.x <= RIGHT + 20 and TOP <= e.y < BOTTOM:
            self.drag_axis = "y"
            self.drag(e)
        elif LEFT <= e.x < RIGHT and TOP <= e.y < BOTTOM:
            index = self.start + (e.y - TOP) // ROW
            self.selected = index if index < len(self.records) else None
            self.draw()

    def drag(self, e):
        if self.detail is not None or self.busy:
            return
        if self.drag_axis == "x":
            thumb = (RIGHT - LEFT) * VIEW_WIDTH / WIDTH
            ratio = (e.x - LEFT - thumb / 2) / (RIGHT - LEFT - thumb)
            self.offset = round(max(0, min(1, ratio)) * (WIDTH - VIEW_WIDTH))
        elif self.drag_axis == "y":
            vh = max(26, (BOTTOM - TOP) * VISIBLE / len(self.records))
            ratio = (e.y - TOP - vh / 2) / (BOTTOM - TOP - vh)
            self.start = round(max(0, min(1, ratio)) * max(0, len(self.records) - VISIBLE))
        self.draw()

    def move(self, rows=0, columns=0):
        if self.detail is not None or self.busy:
            return
        self.start = max(0, min(max(0, len(self.records) - VISIBLE), self.start + rows))
        self.offset = max(0, min(WIDTH - VIEW_WIDTH, self.offset + columns))
        if not self.fast:
            self.busy = True
            self.root.after(random.randint(180, 450), self.loaded)
        self.draw()

    def loaded(self):
        self.busy = False
        self.draw()

    def wheel(self, e):
        steps = -(e.delta // 120) if abs(e.delta) >= 120 else (-1 if e.delta > 0 else 1)
        self.move(columns=steps * 160) if e.state & 1 else self.move(rows=steps * 3)

    def key(self, e):
        if self.busy:
            return
        if e.keysym == "Escape":
            self.close_detail()
        elif e.keysym == "Return":
            self.open_selected()
        elif e.keysym in ("Next", "Prior", "Down", "Up", "Home", "End", "Left", "Right"):
            rows = {"Next": VISIBLE - 1, "Prior": 1 - VISIBLE, "Down": 1, "Up": -1,
                    "Home": -len(self.records), "End": len(self.records)}.get(e.keysym, 0)
            self.move(rows=rows, columns={"Left": -160, "Right": 160}.get(e.keysym, 0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fast", action="store_true", help="Disable loading delays")
    args = parser.parse_args()
    records = json.loads(data_path().read_text(encoding="utf-8"))
    root = tk.Tk()
    LedgerDesk(root, records, fast=args.fast)
    root.mainloop()


if __name__ == "__main__":
    main()
