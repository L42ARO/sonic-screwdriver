# Legacy software test targets

All four targets are fictional Windows desktop applications built with Python's
standard-library Tk. Their controls are painted on a canvas: the agent works from
screenshots, mouse and keyboard. No external service or additional package is needed.

| Target | Domain | Record access | Extraction challenge |
|---|---|---|---|
| [DentaSoft](dentasoft/) | Dental office | Search, results, patient form | Read and update individual records |
| [StockPilot](stockpilot/) | Inventory | Searchable, sortable, paginated grid | Filters, pages, dialogs and writes |
| [LedgerDesk](ledgerdesk/) | Accounting | Continuous wide register, 384 entries | Dense rows, two-axis scrolling, clipped fields, detail tabs |
| [PermitVault](permitvault/) | Municipal permits | Exact-reference lookup, 72 sparse records | Candidate discovery, long gaps, misses, three detail tabs |

Run each app's `.py` file from its folder; `--fast` disables artificial latency.
LedgerDesk and PermitVault are read-only migration fixtures. Their fixed seeds let
evaluators measure missing records, duplicates and field accuracy after interruption
and resumption. They do not implement batching, SDK migration helpers or extraction.

The new targets intentionally differ in their completion evidence: LedgerDesk exposes
a total and an end of list; PermitVault exposes neither. Successful lookups and full
coverage of a caller-specified search interval must not be confused with proof that an
unknown archive has been fully extracted.

Check the new targets locally (from the repository root, with a desktop and Tk):

```powershell
python -B test-target/generate_migration_fixtures.py --check
python -B -m unittest discover -s test-target -p test_migration_targets.py -v
```

These checks exercise paging coverage, horizontal field visibility, final-row access,
detail return position, permit reference editing, stale-result clearing, loading
behavior, and canvas text bounds. Model-driven extraction is a separate evaluation.
