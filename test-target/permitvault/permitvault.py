#!/usr/bin/env python3
"""PermitVault 2001: an exact-reference archive with sparse IDs and tabbed details."""
import argparse
import json
import random
import re
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font

W, H = 940, 660
REFERENCE = re.compile(r"^PV-\d{4}$")
TABS = {
    "Permit": [("reference", "Reference"), ("applicant", "Applicant"), ("type", "Permit type"),
               ("status", "Status"), ("submitted", "Submitted"), ("fee", "Fee (USD)")],
    "Site": [("address", "Site address"), ("district", "District"), ("parcel", "Parcel"),
             ("contractor", "Contractor"), ("description", "Description")],
    "Inspection": [("inspector", "Inspector"), ("inspection_date", "Inspection date"),
                   ("result", "Result"), ("notes", "Notes")],
}


def data_path():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "permitvault.seed.json"


class PermitVault:
    def __init__(self, root, records, fast=False):
        self.root, self.fast = root, fast
        self.records = {r["reference"]: r for r in records}
        self.query, self.caret, self.selected_all = "", 0, False
        self.record, self.tab, self.busy = None, "Permit", False
        self.message = "Enter an exact permit reference to retrieve a file."
        self.buttons = []
        root.title("PermitVault 2001 - Municipal Records")
        root.geometry(f"{W}x{H}")
        root.resizable(False, False)
        self.f = font.Font(root, family="Tahoma", size=10)
        self.bold = font.Font(root, family="Tahoma", size=10, weight="bold")
        self.heading = font.Font(root, family="Georgia", size=22, weight="bold")
        self.c = tk.Canvas(root, width=W, height=H, bg="#d7d4cc", highlightthickness=0)
        self.c.pack()
        self.c.bind("<Button-1>", self.click)
        root.bind("<Key>", self.key)
        self.draw()
        self.c.focus_set()

    def text(self, x, y, value, bold=False, color="#252737", **kw):
        self.c.create_text(x, y, text=str(value), anchor="w", fill=color,
                           font=self.bold if bold else self.f, **kw)

    def rect(self, x, y, w, h, fill, outline=""):
        self.c.create_rectangle(x, y, x + w, y + h, fill=fill, outline=outline)

    def button(self, x, y, w, label, action):
        self.rect(x, y, w, 32, "#eeeae3", "#8b887f")
        self.text(x + 12, y + 16, label, True)
        self.buttons.append((x, y, w, 32, action))

    def draw(self):
        self.c.delete("all")
        self.buttons = []
        self.rect(0, 0, W, 86, "#34374f")
        self.c.create_text(28, 32, text="PermitVault", anchor="w", fill="#ffffff", font=self.heading)
        self.text(30, 64, "MUNICIPAL RECORDS   /   ARCHIVE TERMINAL 2001", color="#dbd9e9")
        self.text(30, 110, "Reference retrieval", True)
        self.text(30, 138, "Format PV-0000  |  Exact matches only; unassigned references are normal.")
        self.rect(30, 160, 230, 34, "#ffffff", "#595f86")
        if self.selected_all and self.query:
            self.rect(38, 166, self.f.measure(self.query), 22, "#bfd2f5")
        self.text(38, 177, self.query)
        if not self.selected_all:
            x = 38 + self.f.measure(self.query[:self.caret])
            self.c.create_line(x, 166, x, 188, fill="#252737")
        self.button(276, 160, 130, "Retrieve", self.retrieve)
        self.button(420, 160, 112, "Clear", self.clear)
        self.text(30, 220, self.message, True)
        if self.record:
            for i, tab in enumerate(TABS):
                self.button(30 + i * 160, 250, 150, f"[ {tab} ]" if tab == self.tab else tab,
                            lambda t=tab: self.change_tab(t))
            self.rect(30, 292, 880, 300, "#f9f8f3", "#aaa79f")
            for i, (key, label) in enumerate(TABS[self.tab]):
                y = 323 + i * 43
                self.text(50, y, label, True)
                value = self.record[key]
                self.text(240, y, value if value != "" else "(not recorded)", width=640)
        else:
            self.rect(30, 250, 880, 342, "#e5e2da", "#aaa79f")
            self.text(230, 405, "No file open. Retrieve a reference above.")
        self.text(30, 625, "Archive service: online   |   Enter: retrieve   |   Ctrl+A: select reference   |   F3: reference field")
        if self.busy:
            self.rect(290, 310, 360, 80, "#fff5ce", "#a89255")
            self.text(324, 350, "Retrieving archive file...", True)

    def change_tab(self, tab):
        self.tab = tab
        self.draw()

    def clear(self):
        if self.busy:
            return
        self.query, self.caret, self.selected_all = "", 0, False
        self.record = None
        self.message = "Enter an exact permit reference to retrieve a file."
        self.draw()

    def retrieve(self):
        if self.busy:
            return
        query = self.query.strip().upper()
        self.query, self.caret, self.selected_all = query, len(query), False
        self.record = None
        if not REFERENCE.fullmatch(query):
            self.message = "Invalid reference. Use PV- followed by exactly four digits."
            self.draw()
            return
        self.busy = True
        self.message = "Contacting archive..."
        self.draw()
        self.root.after(0 if self.fast else random.randint(300, 850), lambda: self.complete(query))

    def complete(self, query):
        self.busy = False
        self.record, self.tab = self.records.get(query), "Permit"
        self.message = f"File {query} retrieved." if self.record else f"No file found for {query}."
        self.draw()

    def click(self, e):
        self.c.focus_set()
        if self.busy:
            return
        if 30 <= e.x < 260 and 160 <= e.y < 194:
            self.selected_all = False
            self.caret = min(range(len(self.query) + 1),
                             key=lambda i: abs(38 + self.f.measure(self.query[:i]) - e.x))
            self.draw()
            return
        for x, y, w, h, action in self.buttons:
            if x <= e.x < x + w and y <= e.y < y + h:
                action()
                return

    def key(self, e):
        if self.busy:
            return
        key, ctrl = e.keysym, bool(e.state & 4)
        if key == "Return":
            self.retrieve()
            return
        if key == "Escape":
            self.clear()
            return
        if key == "F3" or (ctrl and key.lower() == "a"):
            self.selected_all = True
        elif ctrl:
            return
        elif key in ("Left", "Right", "Home", "End"):
            self.selected_all = False
            self.caret = {"Left": max(0, self.caret - 1), "Right": min(len(self.query), self.caret + 1),
                          "Home": 0, "End": len(self.query)}[key]
        elif key in ("BackSpace", "Delete") or (e.char and e.char.isprintable()):
            if self.selected_all:
                self.query, self.caret, self.selected_all = "", 0, False
            if key == "BackSpace" and self.caret:
                self.query = self.query[:self.caret - 1] + self.query[self.caret:]
                self.caret -= 1
            elif key == "Delete":
                self.query = self.query[:self.caret] + self.query[self.caret + 1:]
            elif key != "BackSpace" and len(self.query) < 18:
                self.query = self.query[:self.caret] + e.char.upper() + self.query[self.caret:]
                self.caret += len(e.char)
        self.draw()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fast", action="store_true", help="Disable archive retrieval delays")
    args = parser.parse_args()
    records = json.loads(data_path().read_text(encoding="utf-8"))
    root = tk.Tk()
    PermitVault(root, records, fast=args.fast)
    root.mainloop()


if __name__ == "__main__":
    main()
