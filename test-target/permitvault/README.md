# PermitVault 2001

A fictional municipal permit archive for migration experiments. Standard-library
Python + Tk; everything is painted on one canvas. No native text field, accessibility
record tree, API, export, browse-all screen, next-record button, or displayed total.

```powershell
python permitvault.py          # normal, with archive retrieval delays
python permitvault.py --fast   # no delays; local development
```

## Interface

- Retrieve one **exact reference** in the format `PV-0000` at a time.
- Ctrl+A, Backspace/Delete, arrows, Home/End, F3 (select reference), Enter (retrieve).
- A hit opens three tabs: **Permit**, **Site**, and **Inspection**. All are needed
  for a complete record; a new lookup resets to Permit.
- A miss explicitly says **No file found**. Malformed input has a separate validation
  message. Both clear the old file so stale details cannot be mistaken for a hit.
- Unrecorded values appear as `(not recorded)`, not invented defaults.
- Clear or Escape closes the file; input is ignored while retrieval is in progress.

## Example developer guide

> Enter a permit reference and click Retrieve. If found, read Permit, Site, and
> Inspection. Use reference as identity, since applicants repeat. An absent reference
> shows No file found. Try candidates within the configured search bounds, recording
> both hits and misses. Never conclude the archive is exhausted from consecutive misses.

Search bounds and cost limits belong to the extraction caller. The UI reveals the
reference format, not which references are assigned. An unknown-bound discovery run
must report its explored range and stopping reason rather than claiming completeness.

## Ground truth for evaluators

The immutable `permitvault.seed.json` contains **72 permits, 15 fields each**. Assigned
references are sparse between `PV-0003` and `PV-0999`, with **no assigned references
from PV-0300 through PV-0699** and a hit at PV-0999. A bounded evaluation over
PV-0000 through PV-0999 should produce exactly 72 unique records and 928 misses.
This interval is evaluator knowledge, not an assignment list furnished to the agent.

Every launch starts empty. The source is read-only, so no reset is required. Dates use
ISO format, fees are decimal strings in USD, and empty seed strings correspond to
`(not recorded)`. Repeated applicants, missing contractors and pending inspections
exercise identity and missing-value handling.

From `test-target/`, use `python generate_migration_fixtures.py` to regenerate seeds,
or `python generate_migration_fixtures.py --check` to verify them. Evaluated agents
must read the screen, never these ground-truth files.
