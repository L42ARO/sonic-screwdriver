# evals

Behavioural tests for the agent. Each case runs a real operation on a real target app
through the compute-box and the local-agent, then checks two things against ground truth:

- **the job's result**: the status (succeeded or failed), the output, or the error code;
- **the app's own data file**: the expected change for writes, or no change at all for
  reads and refused writes.

Before every case the target app is restarted from its seed data, so cases are
independent and each one starts from the app's first screen.

## Run

The compute-box (OpenAI brain) and a local-agent must already be running and connected.
Don't touch the computer during a run.

```
python evals/run.py                         # every suite
python evals/run.py stockpilot              # one suite
python evals/run.py dentasoft -k balance    # cases whose name contains "balance"
python evals/run.py --repeat 3              # each case three times, to measure consistency
python evals/run.py dentasoft --cold-start  # AI must discover and open the closed app
python evals/run.py dentasoft --configure-only # register installation and operations; no jobs
```

Run this runner on the target Windows machine: it registers the base Python executable
and absolute test-script paths as machine installations, preserving other program IDs.
Project programs and operations are synced before running cases. The default mode still
opens a freshly seeded app before each job. `--cold-start` only stops the app and removes
its live data, leaving launch to the model's application tools. Neither mode makes data
reset part of production application launch. Cold-start mode requires the OpenAI brain;
existing scripted click fixtures do not choose application tools themselves.

Each case prints PASS or FAIL with steps, seconds, cost and job id, followed by every
difference found. Open the job id in the viewer (`http://127.0.0.1:8080/jobs/<id>`) to see
each step's screenshot. A JSON report is written to `evals/results/`.

## Layout

```
run.py                      the runner (standard library only)
make_cases.py               writes each suite's cases.json from the apps' seed data
suites/<suite>/
  suite.json                project name, target app, shared context for every operation
  operations.json           the operations, as callers would sync them
  cases.json                generated: inputs and expected results
```

## Matching rules

- Objects are compared on the expected keys only; extra output fields are fine.
- Lists are compared as sets: order doesn't matter, but nothing may be missing or extra.
- Numbers match within half a cent. Strings ignore case and repeated spaces.
- An expected empty value may be left out of the output.

## Adding cases

Edit `make_cases.py` and rerun it (`python evals/make_cases.py`). Derive expected values
from the seed data rather than typing them, so they can't drift from the app.

## Batch and migration extraction

`extraction.py` exercises the Python SDK against all four targets and compares results
with fixed synthetic fixtures. Only the evaluator reads the ground truth; the model
receives field schemas, a navigation guide, scope and optional search bounds, never a
list of assigned IDs. Target apps are restarted as needed. Run on the target Windows
machine with the compute-box and local-agent connected:

```powershell
sdk/python/.venv/Scripts/python.exe evals/extraction.py dentasoft stockpilot ledgerdesk permitvault --mode both --batch-size 5 --check-resume
```

Set `SONIC_URL`, `SONIC_API_KEY`, and `SONIC_MACHINE`, or use `--credentials` with a
local credential JSON. Reports and caller-owned JSONL destination data go to ignored
`evals/results/`. `--max-batches` limits iteration; server spend and execution caps apply.
`--migration-seconds 600` sets a soft ten-minute budget per migration, checked between
batches so an active job can finish and its records can be saved and acknowledged.
Actual duration can exceed that budget by one bounded job. Such runs are labeled
incomplete and retain their session IDs; they are coverage-at-budget measurements.
Do not interact with the desktop while the agent is running.

For isolated development, `go run ./cmd/extraction-eval-box` from `compute-box/` starts
an evaluation-only box at localhost:8091, with its own database and credentials under
`evals/results/extraction-runtime/`. It reads the usual model settings and spend cap
from `.env`; it does not change the normal development database. Connect a local-agent
with that generated machine token and `SONIC_CONFIG_DIR` pointing to an isolated folder.
Never commit credential JSON, runtime logs, screenshots, or real extracted data.

Metrics include source coverage, field accuracy (including missing records in its
denominator), accuracy on retrieved records, exact-record accuracy, duplicate deliveries,
invented IDs, missing IDs, per-field differences, time, model cost and throughput. Batch
count fulfillment is separate from full-source coverage. PermitVault's evaluation scope
is PV-0000..PV-0999, not an unknown unbounded archive. Both completed and incomplete
runs are reported; partial progress is not presented as full migration success.
Saved records from failed jobs are delivered and written before recording the failure.
Reports distinguish backend-captured unique records from SDK-delivered records and list
any captured IDs that did not reach the destination. A partial batch never turns a
failed migration into a completed one.

`--check-resume` reconnects before the first acknowledgment and checks that the exact
pending job/output is replayed. This checks SDK delivery reconnection, not killing a
running desktop job. Backend tests separately check database reopen and checkpoint
commit behavior. Scorer checks: `python -m unittest discover -s evals -p test_extraction.py`.

For a real desktop failure-delivery check, start an isolated box and dedicated agent,
then run (the supplied PID must belong to that disposable test agent):

```powershell
sdk/python/.venv/Scripts/python.exe evals/desktop_partial.py --credentials evals/results/extraction-runtime/credentials.json --database evals/results/extraction-runtime/compute-box.db --agent-pid <test-agent-pid> --run-id desktop-partial-check
```

This opens DentaSoft and uses the real model and SDK. After the backend durably saves
the first patient, it disconnects the test agent. It checks that the failed job's
record reaches the destination, replays before acknowledgment, matches ground truth,
and gets a delivery receipt without advancing the failed navigation checkpoint.
Fault evidence and pass/fail checks are written alongside the report. It is a focused
failure-path test, not a full-source migration benchmark. Extraction keyboard actions
with registered programs stop on foreground-window mismatch rather than typing into
an unrelated application.

## Unattended full desktop rerun

`unattended.py` owns an isolated evaluation server and local agent, then executes all
eight app/mode cases without chat input. It saves each case's report and destination,
continues after a recorded extraction failure, and stops its processes at the end.
Migration has no ten-minute cutoff; individual job limits still apply. Defaults are
a $50 total model budget, 1,000 batches per migration, and a 24-hour outer limit.
Keep the desktop unlocked and leave the mouse and keyboard idle during evaluation.

```powershell
# From compute-box/:
go build -o ../evals/results/extraction-box-unattended.exe ./cmd/extraction-eval-box
# From oss/, using a new run ID:
sdk/python/.venv/Scripts/python.exe evals/unattended.py --run-id full-rerun
```

Launch it as a separate background process to survive the chat ending. Runtime logs
and credentials are under `results/<run-id>-runtime/`; progress and final cleanup
status are in `results/<run-id>.supervisor.json`. The ordinary extraction JSON/Markdown
report is updated after each case. To cancel, create `results/<run-id>.stop`; the
supervisor checks it every two seconds and stops its children. A completed supervisor
means the evaluation finished, not that every migration succeeded. Inspect the report.

## SDK backend contracts

The TypeScript and Go clients also run against a real local compute-box with SQLite,
authentication, schema validation, job queues, SSE and acknowledgment endpoints. A
simulated agent/brain supplies protocol fixtures: these checks make no model calls and
perform no desktop input. Build the TypeScript SDK first, then from `compute-box/`:

```powershell
$env:SONIC_SDK_CONTRACTS = "1"
go test ./internal/routes -run TestSDKExtractionContracts -v
```

The opt-in test invokes both client drivers and verifies batch retrieval, failed-job
partial delivery, recovery without execution, reconnect/replay, acknowledgment,
continuation and explicit retry from the last successful checkpoint.

Aggregate README charts and their historical limitations are documented in
[`benchmarks/`](benchmarks/README.md).
