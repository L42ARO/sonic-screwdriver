# LedgerDesk 2006

A fictional accounting register for migration experiments. Standard-library Python +
Tk, with all data and controls painted on one canvas, like the existing targets.
There is no API, export button, native table, or clipboard data extraction.

```powershell
python ledgerdesk.py          # normal, with short loading delays
python ledgerdesk.py --fast   # no delays; local development
```

## Interface

- One continuous register: **384 entries, 14 fields**, 18 visible rows. No pagination.
- Vertical wheel, Up/Down, PgUp/PgDn, Home/End and a draggable vertical scrollbar.
- Horizontal scrollbar, Left/Right, or Shift+wheel reveal additional columns. Row
  numbers remain visible, while entry references can scroll out of view.
- Partial columns are hidden; long cell text is clipped. Double-click a row, or
  select it and choose **Open entry**, to read full values in **Entry** and **Payment**.
- **Back to register** or Escape preserves scroll position and selection.
- Footer shows the row interval and total, including the final entry.
- Loading overlays ignore input until the next screen is ready.

## Example developer guide

> The posting register opens at startup. Work down the rows using the vertical
> scrollbar or Page Down. More fields are off-screen to the right. Double-click an
> entry to read full values; inspect both Entry and Payment, then return to the
> register. Use entry reference as identity; payees and invoice numbers repeat.
> Extract all entries, including credits and zero amounts. Reach the end of the
> register and reconcile with the displayed total.

This describes navigation, not a pre-enumerated list of IDs. The target is deliberately
read-only so an extraction run cannot change the source dataset.

## Ground truth for evaluators

`ledgerdesk.seed.json` is the immutable source fixture. Every launch starts at the
first row; there is no separate mutable data file or reset step. All 14 keys are
available through the UI. Money is represented as decimal strings in USD, dates as
ISO dates, and empty memo values as blank cells. Duplicate payees and invoice numbers,
negative credits, zero values, and long descriptions exercise extraction fidelity.

From `test-target/`, regenerate with `python generate_migration_fixtures.py`, or verify
with `python generate_migration_fixtures.py --check`. Seeds are evaluator ground truth;
an agent being evaluated must only interact with the app through its screen.
