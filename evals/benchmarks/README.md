# Extraction performance snapshots

When present, `latest.json` contains the completed unattended rerun after the delivery
fix and input guard. It is finalized only after all eight cases have reports and the
supervisor has stopped its children. The finalizer rechecks caller destinations and
persisted captured drafts against fixtures before generating public aggregate data.
It copies no record payloads, job/session IDs, credentials or screenshots.

The latest README graphs use this snapshot. They count a record as correct only when
every requested field matches. Migration completion requires both an agent exhaustion
claim and full source-identity coverage; a premature claim is labeled as incorrect.
Retrieved-field accuracy and full-source field accuracy have separate denominators.
The rerun removes the old ten-minute cutoff but retains individual job execution
limits, a 1,000-batch limit, $50 model-spend cap and 24-hour supervisor limit. These
limits do not guarantee that a job or migration will complete.

After an unattended run finishes, publish its aggregate metrics with:

```powershell
sdk/python/.venv/Scripts/python.exe evals/finalize_benchmarks.py --run-id <run-id>
```

The December 2 rerun attempted all eight cases, but a Windows status-file sharing
violation stopped the harness during the final PermitVault migration. Its three
already-delivered records were scored offline from the unchanged caller destination;
persisted running-job drafts were audited without treating that job as successful.
The supervisor remains recorded as stopped, and the snapshot marks the interruption.
No desktop work or model calls were repeated during this recovery. Later supervisor
writes retry transient Windows sharing violations; a temporarily locked heartbeat
file no longer terminates the extraction run.

The older snapshot below remains available as historical evidence.

`2026-11-30-baseline.json` contains aggregate, fixture-verified metrics from the
`validated-final` desktop run. It intentionally contains no credentials, screenshots,
individual source records, patient details, machine tokens, or local filesystem paths.
Its source-report SHA-256 identifies the original private runtime report.

This baseline was recorded **before the partial-result delivery fix and the later
foreground keyboard-input guard**. It uses the Python SDK, `gpt-6-luna`, low reasoning,
one recorded run per application/mode, five records per batch, and a nominal 600-second
migration budget checked between jobs. It is not an SDK speed comparison or a repeat-run
statistical estimate. Incomplete runs may fail early or exceed the soft budget by the
duration of an active job.

| Target | Source records | Fields per record | Access pattern |
|---|---:|---:|---|
| DentaSoft | 12 | 12 | Last-name prefix search, then individual forms |
| StockPilot | 46 | 7 | Paginated product grid |
| LedgerDesk | 384 | 14 | Wide register and detail tabs |
| PermitVault | 72 | 15 | Exact-reference queries and three tabs |

PermitVault was searched within PV-0000..PV-0999. Coverage of that interval is not proof
of completeness for an unknown unbounded archive.

The plots use **correct unique records**, verified against every requested fixture
field. Batch fulfillment divides by the five requested records; migration coverage
divides by the full source count. Throughput is correct unique delivered records divided
by total elapsed minutes, including startup/navigation. Extra or duplicate deliveries
cannot inflate those metrics.
String comparison ignores case and repeated whitespace; numeric fields match within
half a cent, following the evaluator's matching rules. Missing requested fields count
as incorrect. Exact-record correctness requires every requested field to match.

Captured counts were audited from persisted job drafts and checked against the same
synthetic fixtures. Delivered counts refer to the original SDK destination. In the old
failure path, valid drafts could remain undelivered: PermitVault batch captured 3 but
delivered 0; DentaSoft migration captured 1 but delivered 0; LedgerDesk migration captured
11 unique records but delivered 10. Offline exports of those drafts are not counted as
original delivery or used to revise timing/throughput measurements.

Subsequent **live desktop** checks after the delivery fix recorded:

- Normal DentaSoft extraction: one patient delivered, all 12 fields correct, 85.46s.
- Disconnect after durable capture: one patient delivered as partial output, all 12
  fields correct, 133.56s. Reconnection replayed the pending output; the receipt kept
  the failed navigation checkpoint uncommitted.

These are focused one-patient delivery regressions, not a rerun of the full matrix.
TypeScript and Go have separate HTTP/SSE and real-backend contract checks; no new desktop
performance numbers are claimed for those clients.

## Regenerate charts

From the repository root, with a Python development environment:

```powershell
python -m pip install -r evals/requirements-plots.txt
python evals/plot_benchmarks.py
```

The plotter reads only the committed aggregate snapshot. It creates README SVGs under
`.github/benchmarks/` and ignored PNG previews under `evals/results/benchmark-preview/`.
It does not contact a server, call a model, or control the desktop.

Fresh measurements should be recorded as a new dated snapshot after running the
[desktop evaluator](../README.md#batch-and-migration-extraction). Do not overwrite
historical counts with recovered records or present the baseline as post-fix results.
