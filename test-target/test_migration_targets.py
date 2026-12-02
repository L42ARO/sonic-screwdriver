"""Tk integration checks for migration navigation, source coverage and stale results.

Run: python -B -m unittest discover -s test-target -p test_migration_targets.py -v
Requires a desktop with Tk; no model, agent, credentials or network required.
"""
import importlib.util
import json
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / name / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    records = json.loads(module.data_path().read_text(encoding="utf-8"))
    return module, records


class MigrationTargets(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(error)

    def tearDown(self):
        self.root.destroy()
        self.assertEqual(self.errors, [], "Tk callback raised an exception")

    def test_ledger_page_navigation_covers_every_record(self):
        mod, records = load("ledgerdesk")
        app = mod.LedgerDesk(self.root, records, fast=True)
        seen = set()
        positions = set()
        while app.start not in positions:
            positions.add(app.start)
            seen.update(r["id"] for r in records[app.start:app.start + mod.VISIBLE])
            app.key(SimpleNamespace(keysym="Next"))
        self.assertEqual(len(seen), 384)
        self.assertEqual(seen, {r["id"] for r in records})
        self.assertEqual(app.start + mod.VISIBLE, len(records))
        app.key(SimpleNamespace(keysym="Home"))
        self.assertEqual(app.start, 0)

    def test_ledger_columns_and_details_preserve_position(self):
        mod, records = load("ledgerdesk")
        app = mod.LedgerDesk(self.root, records, fast=True)
        exposed = set()
        for offset in range(0, mod.WIDTH, 160):
            app.move(columns=160 if offset else 0)
            x = mod.LEFT + 48 - app.offset
            for key, _, width in mod.COLUMNS:
                if x >= mod.LEFT + 48 and x + width <= mod.RIGHT:
                    exposed.add(key)
                x += width
        self.assertEqual(exposed, {key for key, _, _ in mod.COLUMNS})
        app.move(rows=55)
        position = app.start, app.offset
        app.click(SimpleNamespace(x=100, y=mod.TOP + 5))
        app.open_selected()
        self.assertEqual(app.detail, 55)
        app.change_tab("Payment")
        self.assertEqual(app.tab, "Payment")
        app.key(SimpleNamespace(keysym="Next"))
        app.close_detail()
        self.assertEqual((app.start, app.offset), position)

    def test_ledger_scrollbar_end_and_final_record(self):
        mod, records = load("ledgerdesk")
        app = mod.LedgerDesk(self.root, records, fast=True)
        app.click(SimpleNamespace(x=mod.RIGHT + 10, y=mod.BOTTOM - 1))
        self.assertEqual(app.start, len(records) - mod.VISIBLE)
        app.open_row(SimpleNamespace(x=100, y=mod.BOTTOM - 1))
        self.assertEqual(app.detail, len(records) - 1)

    def test_permit_hit_tabs_miss_and_validation(self):
        mod, records = load("permitvault")
        app = mod.PermitVault(self.root, records, fast=True)
        app.query = "pv-0003"
        app.retrieve()
        self.root.update()
        self.assertEqual(app.record["reference"], "PV-0003")
        for tab in mod.TABS:
            app.change_tab(tab)
        app.query = "PV-0500"
        app.retrieve()
        self.assertIsNone(app.record, "Previous hit must disappear immediately")
        self.root.update()
        self.assertIsNone(app.record)
        self.assertIn("No file found", app.message)
        app.query = "PV-9999x"
        app.retrieve()
        self.assertIn("Invalid reference", app.message)
        self.assertFalse(app.busy)
        app.query = "PV-0999"
        app.retrieve()
        self.root.update()
        self.assertEqual(app.record["reference"], "PV-0999")
        self.assertEqual(app.tab, "Permit")

    def test_permit_keyboard_replaces_selected_reference(self):
        mod, records = load("permitvault")
        app = mod.PermitVault(self.root, records, fast=True)
        app.query, app.caret = "PV-0003", 7
        app.key(SimpleNamespace(keysym="a", state=4, char=""))
        for character in "pv-0999":
            app.key(SimpleNamespace(keysym=character, state=0, char=character))
        self.assertEqual(app.query, "PV-0999")
        app.key(SimpleNamespace(keysym="Return", state=0, char=""))
        self.root.update()
        self.assertEqual(app.record["reference"], "PV-0999")

    def test_loading_blocks_input_and_eventually_completes(self):
        mod, records = load("permitvault")
        app = mod.PermitVault(self.root, records)
        app.query = "PV-0003"
        app.retrieve()
        self.assertTrue(app.busy)
        app.key(SimpleNamespace(keysym="Escape", state=0, char=""))
        self.assertEqual(app.query, "PV-0003")
        self.root.after(1100, self.root.quit)
        self.root.mainloop()
        self.assertFalse(app.busy)
        self.assertEqual(app.record["reference"], "PV-0003")
        app.c.destroy()
        mod, records = load("ledgerdesk")
        app = mod.LedgerDesk(self.root, records)
        app.move(rows=10)
        self.assertTrue(app.busy)
        app.move(rows=10)
        self.assertEqual(app.start, 10)
        self.root.after(650, self.root.quit)
        self.root.mainloop()
        self.assertFalse(app.busy)

    def test_canvas_text_stays_inside_window(self):
        for name, cls in (("ledgerdesk", "LedgerDesk"), ("permitvault", "PermitVault")):
            mod, records = load(name)
            app = getattr(mod, cls)(self.root, records, fast=True)
            states = [None, *(('Entry', 'Payment') if name == 'ledgerdesk' else mod.TABS)]
            for tab in states:
                if tab is not None:
                    if name == "ledgerdesk":
                        app.selected = 1
                        app.open_selected()
                    else:
                        app.record = records[1]
                    app.change_tab(tab)
                for item in app.c.find_all():
                    if app.c.type(item) == "text":
                        x1, y1, x2, y2 = app.c.bbox(item)
                        self.assertGreaterEqual(x1, 0)
                        self.assertGreaterEqual(y1, 0)
                        self.assertLessEqual(x2, mod.W, app.c.itemcget(item, "text"))
                        self.assertLessEqual(y2, mod.H)
            app.c.destroy()

    def test_fixture_identity_gaps_and_field_coverage(self):
        ledger, entries = load("ledgerdesk")
        permits, files = load("permitvault")
        self.assertEqual(len({r["id"] for r in entries}), 384)
        self.assertEqual(len({r["reference"] for r in files}), 72)
        self.assertEqual(set(entries[0]), {key for key, _, _ in ledger.COLUMNS})
        self.assertEqual(set(files[0]), {key for fields in permits.TABS.values() for key, _ in fields})
        refs = {r["reference"] for r in files}
        self.assertTrue(all(f"PV-{n:04d}" not in refs for n in range(300, 700)))
        self.assertIn("PV-0999", refs)
        self.assertEqual(sum(f"PV-{n:04d}" not in refs for n in range(1000)), 928)


if __name__ == "__main__":
    unittest.main()
