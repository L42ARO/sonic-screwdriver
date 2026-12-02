"""Real SDK extraction evaluation against four synthetic legacy apps.

Run with sdk/python/.venv/Scripts/python.exe evals/extraction.py --help.
Only the evaluator reads fixtures. Neither fixtures nor assigned record IDs are sent
to the model. Caller-provided search bounds are explicitly reported as scope.
"""
import argparse
import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time

from pydantic import create_model
from sonic_screwdriver import Sonic, Program, SonicError

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals" / "results"

SPECS = {
    "dentasoft": {
        "key": "id", "seed": "patients.seed.json", "title": "DentaSoft",
        "guide": "Use DentaSoft. If login is showing enter drsmith / molar123. Its fields only support typing and Backspace, not Ctrl+A. F3 focuses Patient ID. Search by exact Patient ID or Last Name prefix, press Find, then select a result to read the Patient Record panel. For full traversal, search each last-name initial A through Z and read every result for that initial; no pre-enumerated patient IDs are supplied. Clear the Patient ID before searching last names. Inspect all record fields including policy, last visit and notes; zoom if needed. Dismiss no-results dialogs. Do not edit or save patient records. Wait for Please wait to clear.",
        "scope": "Extract every patient by traversing all last-name initials A through Z. Preserve all fields, including blanks.",
    },
    "stockpilot": {
        "key": "sku", "seed": "stockpilot.seed.json", "title": "StockPilot",
        "guide": "Use StockPilot. Close Tip of the day if present. Choose Products in the sidebar. Clear search, use all categories and turn off Low stock only. The product grid has 15 rows per page. Use Next until the final page, reading the footer total. All product fields are in the grid; double-click a row for full detail text if clipped, then close the dialog. Use SKU as identity. Never adjust stock or create products.",
        "scope": "Extract every product across all pages and reconcile the count with the footer total.",
    },
    "ledgerdesk": {
        "key": "id", "seed": "ledgerdesk.seed.json", "title": "LedgerDesk",
        "guide": "Use LedgerDesk. The posting register opens at startup. Vertical scrolling or Page Down reveals more rows; horizontal scrolling or Left/Right reveals more columns. Row numbers remain visible; references can scroll off screen. Double-click a row to see its full fields on Entry and Payment tabs. Escape returns to exactly the same position. Read all 14 fields; field keys id/date/vendor/description/account/department/net/tax/total/status/invoice/due/method/memo correspond to the displayed labels. Blank memo is an empty string. Dates are ISO, money is a decimal string without dollar signs. The footer shows rows and total. Use entry reference, not vendor or invoice, as identity.",
        "scope": "Extract every posting register entry, including zero amounts and negative credits. Reconcile with the displayed total.",
    },
    "permitvault": {
        "key": "reference", "seed": "permitvault.seed.json", "title": "PermitVault",
        "guide": "Use PermitVault. Click the reference field, Ctrl+A, type an exact PV-0000-style reference and press Enter or Retrieve. Hits have Permit, Site and Inspection tabs; read all three. No file found is a miss; Invalid reference is a different error. Missing field values shown as (not recorded) map to empty strings. F3 selects the reference field. There is no browse-all screen, next record or displayed total. References are sparse; arbitrarily long gaps do not establish exhaustion. Read records only through the UI.",
        "scope": "Search all references PV-0000 through PV-0999 inclusive, saving every hit and tracking tried candidates in the scratchpad. Finish only after this bounded range is exhausted. This proves coverage of that range, not an unbounded archive.",
    },
}


def fixtures(name):
    spec = SPECS[name]
    data = json.loads((ROOT / "test-target" / name / spec["seed"]).read_text(encoding="utf-8"))
    return data["products"] if name == "stockpilot" else data


def normalized(value):
    if value is None:
        return ""
    return " ".join(str(value).split()).casefold()


def equal(expected, actual):
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return abs(Decimal(str(expected)) - Decimal(str(actual))) < Decimal("0.005")
        except (InvalidOperation, TypeError, ValueError):
            return False
    return normalized(expected) == normalized(actual)


def score(expected, actual, key):
    truth = {normalized(r[key]): r for r in expected}
    by_id = {}
    duplicates, invented = [], []
    for row in actual:
        identity = normalized(row.get(key, ""))
        if identity in by_id:
            duplicates.append(identity)
        if identity not in truth:
            invented.append(identity)
        by_id.setdefault(identity, []).append(row)
    missing, differences = [], []
    fields_correct = exact = matched = 0
    total_fields = sum(len(r) for r in expected)
    for identity, row in truth.items():
        candidates = by_id.get(identity, [])
        if not candidates:
            missing.append(row[key])
            continue
        matched += 1
        # Score the last delivery; flag conflicting repeated identities separately.
        found = candidates[-1]
        wrong = []
        for field, value in row.items():
            if field in found and equal(value, found[field]):
                fields_correct += 1
            else:
                wrong.append({"field": field, "expected": value, "actual": found.get(field)})
        exact += not wrong
        if wrong:
            differences.append({"identity": row[key], "fields": wrong})
    pct = lambda numerator, denominator: round(100 * numerator / denominator, 2) if denominator else None
    return {
        "expected_records": len(expected), "delivered_records": len(actual),
        "matched_unique_records": matched, "coverage_pct": pct(matched, len(expected)),
        "field_accuracy_pct": pct(fields_correct, total_fields),
        "field_accuracy_on_retrieved_pct": pct(fields_correct, sum(len(truth[i]) for i in truth if i in by_id)),
        "exact_record_accuracy_pct": pct(exact, len(expected)),
        "exact_record_accuracy_on_retrieved_pct": pct(exact, matched),
        "duplicate_deliveries": duplicates, "invented_ids": invented,
        "missing_ids": missing, "differences": differences,
    }


def stop_target(name):
    # Exact script path suffix, restricted to the target Python process. Never stop
    # unrelated Python applications or the agent/server.
    script = str(Path("test-target") / name / f"{name}.py")
    escaped = script.replace("'", "''")
    command = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
               f"Where-Object {{ $_.CommandLine -and $_.CommandLine.Replace('/', '\').Contains('{escaped}') }} | "
               "ForEach-Object { Stop-Process -Id $_.ProcessId }")
    subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def start_target(name):
    stop_target(name)
    script = ROOT / "test-target" / name / f"{name}.py"
    # --reset only for mutable targets, restoring their existing evaluation contract.
    args = [getattr(sys, "_base_executable", sys.executable), str(script)]
    if name in ("dentasoft", "stockpilot"):
        args.append("--reset")
    process = subprocess.Popen(args, cwd=script.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return process


async def setup(name, connection):
    spec = SPECS[name]
    expected = fixtures(name)
    fields = {k: (type(v), ...) for k, v in expected[0].items()}
    model = create_model(name.title() + "Record", **fields)
    project = Sonic(project=f"{name}-extraction-eval", machine=connection["machine"],
                    url=connection["url"], api_key=connection["api_key"],
                    programs={name: Program(description=spec["guide"])})
    async def extract_records():
        pass
    extract_records.__annotations__ = {"return": list[model]}
    extract_records.__doc__ = "Extract records from the legacy application.\n\n" + spec["guide"]
    operation = project.operation(extract_records)
    try:
        response = await project._request("GET", f"/v1/machines/{connection['machine']}/programs")
        installed = response.json()
        script = ROOT / "test-target" / name / f"{name}.py"
        installed[name] = {"executable": getattr(sys, "_base_executable", sys.executable),
                           "args": [str(script)], "working_directory": str(script.parent),
                           "window_title_contains": spec["title"]}
        await project._request("PUT", f"/v1/machines/{connection['machine']}/programs", json=installed)
        await project.sync()
    except BaseException:
        await project.aclose()
        raise
    return project, operation, expected


async def run_case(name, mode, args, connection):
    spec = SPECS[name]
    project, operation, expected = await setup(name, connection)
    destination = RESULTS / f"{args.run_id}-{name}-{mode}.jsonl"
    if destination.exists():
        await project.aclose()
        raise RuntimeError(f"Unreported destination already exists: {destination}. Inspect its progress manifest/session before reusing this run ID.")
    report = {"program": name, "mode": mode, "scope": spec["scope"], "status": "running",
              "model": connection.get("model", "server configured"), "reasoning": connection.get("reasoning", "server configured"),
              "session_id": None, "jobs": [], "completed": False, "resume_replay_verified": False,
              "source_changed": False, "batch_size": args.batch_size}
    if mode == "migration":
        report["evaluation_budget_seconds"] = args.migration_seconds
    manifest = destination.with_suffix(".progress.json")
    def checkpoint():
        manifest.write_text(json.dumps(report, indent=2), encoding="utf-8")
    rows, started, replayed = [], time.monotonic(), False
    process = None
    try:
        process = start_target(name)
        await asyncio.sleep(3)
        if mode == "batch":
            batch = await operation.batch(limit=args.batch_size, key=spec["key"],
                instruction=spec["scope"] + f" For this independent request return at most {args.batch_size} records, then stop.")
            batches = [batch]
            # A bounded batch can legitimately return any records within the scope;
            # report requested-count fulfillment separately from full-source coverage.
            report["completed"] = not batch.partial
            if batch.error:
                report["error"] = {"code": batch.error.code, "message": batch.error.message}
            for batch in batches:
                rows.extend(r.model_dump(mode="json") for r in batch.records)
                report["jobs"].append(batch.job_id)
        else:
            migration = await operation.migrate(batch_size=args.batch_size, key=spec["key"],
                instruction=spec["scope"], max_batches=args.max_batches)
            report["session_id"] = migration.id
            checkpoint()
            while True:
                try:
                    batch = await anext(migration)
                except StopAsyncIteration:
                    report["completed"] = True
                    break
                report["jobs"].append(batch.job_id)
                if batch.partial:
                    report.setdefault("partial_jobs", []).append(batch.job_id)
                checkpoint()
                new_rows = [r.model_dump(mode="json") for r in batch.records]
                rows.extend(new_rows)
                # Persist destination data before acknowledgment, even if later jobs fail.
                with destination.open("a", encoding="utf-8") as stream:
                    for row in new_rows:
                        stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                if args.check_resume and not replayed:
                    # Reconstruct the SDK session without acknowledgment: the server
                    # must replay this exact job rather than touch the desktop again.
                    migration = await project.resume(migration.id, max_batches=args.max_batches)
                    replay = await anext(migration)
                    report["resume_replay_verified"] = replay.job_id == batch.job_id and replay.records == batch.records
                    if not report["resume_replay_verified"]:
                        raise RuntimeError("pending batch was not replayed exactly")
                    batch, replayed = replay, True
                await batch.ack()
                print(f"{name} migration: {len(rows)} delivered, batch {len(report['jobs'])}, done={batch.done}", flush=True)
                if batch.done:
                    report["completed"] = True
                    break
                if batch.error:
                    raise batch.error
                if args.migration_seconds and time.monotonic() - started >= args.migration_seconds:
                    raise SonicError("evaluation_time_limit", f"reached the {args.migration_seconds}s evaluation budget between batches; session {migration.id} remains resumable")
                if not batch.done and len(report["jobs"]) >= args.max_batches:
                    raise SonicError("migration_limit", f"reached evaluation limit of {args.max_batches} batches; session remains resumable")
        report["status"] = "completed" if report["completed"] else "incomplete"
    except Exception as error:
        report["status"] = "incomplete"
        report["error"] = {"code": getattr(error, "code", type(error).__name__), "message": str(error)}
        job_id = getattr(error, "job_id", None)
        if job_id and job_id not in report["jobs"]:
            report["jobs"].append(job_id)
    finally:
        report["seconds"] = round(time.monotonic() - started, 2)
        report["cost_usd"], report["steps"] = 0, 0
        captured_rows = []
        for job in report["jobs"]:
            try:
                details = (await project._request("GET", f"/v1/jobs/{job}")).json()
                data = details["job"]
                captured_rows.extend((data.get("output") or {}).get("records", []) if data["status"] == "succeeded"
                                     else details.get("partial_records", []))
                report["cost_usd"] += data["cost_usd"]
                report["steps"] += data["steps"]
            except Exception:
                report["usage_unavailable"] = True
        if name in ("dentasoft", "stockpilot"):
            datafile = ROOT / "test-target" / name / ("patients.json" if name == "dentasoft" else "stockpilot.json")
            if datafile.exists():
                data = json.loads(datafile.read_text(encoding="utf-8"))
                seed = json.loads((ROOT / "test-target" / name / spec["seed"]).read_text(encoding="utf-8"))
                report["source_changed"] = data != seed
        report.update(score(expected, rows, spec["key"]))
        captured = score(expected, captured_rows, spec["key"])
        report["captured_unique_records"] = len({normalized(r.get(spec["key"], "")) for r in captured_rows})
        report["captured_matched_unique_records"] = captured["matched_unique_records"]
        report["captured_invented_ids"] = captured["invented_ids"]
        report["captured_coverage_pct"] = captured["coverage_pct"]
        delivered_ids = {normalized(r.get(spec["key"], "")) for r in rows}
        report["undelivered_captured_ids"] = sorted({r[spec["key"]] for r in captured_rows
            if normalized(r.get(spec["key"], "")) not in delivered_ids})
        checkpoint()
        report["records_per_minute"] = round(60 * len(rows) / report["seconds"], 2) if report["seconds"] else 0
        if mode == "batch":
            report["requested_records"] = args.batch_size
            report["requested_count_fulfillment_pct"] = round(100 * min(len(rows), args.batch_size) / args.batch_size, 2)
            destination.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        await project.aclose()
        if process is not None and process.poll() is None:
            process.terminate()
            await asyncio.to_thread(process.wait, 5)
    return report


def write_report(args, reports):
    path = RESULTS / f"{args.run_id}-extraction-report.json"
    path.write_text(json.dumps({"run_id": args.run_id, "comparison": "ground truth read only by evaluator",
                               "migration_budget_seconds": args.migration_seconds, "results": reports}, indent=2), encoding="utf-8")
    lines = ["# Extraction evaluation", "", f"Run: {args.run_id}", "",
             "Coverage and field accuracy use the full fixture denominator, including missing records. Batch count fulfillment is separate. Incomplete runs are not full migration results.", "",
             "| Program | Mode | Status | Captured unique | Delivered | Coverage | Exact / retrieved | Fields / retrieved | Time (s) | Cost (USD) |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in reports:
        lines.append(f"| {r['program']} | {r['mode']} | {r['status']} | {r.get('captured_unique_records', 'not recorded')} | {r['delivered_records']} | {r['coverage_pct']}% | {r.get('exact_record_accuracy_on_retrieved_pct')}% | {r['field_accuracy_on_retrieved_pct']}% | {r['seconds']} | {r['cost_usd']:.5f} |")
    for r in reports:
        if r.get("error"):
            lines.extend(["", f"- {r['program']} / {r['mode']}: {r['error']['message']}"])
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Report: {path}", flush=True)


async def main(args):
    RESULTS.mkdir(parents=True, exist_ok=True)
    if args.credentials:
        connection = json.loads(Path(args.credentials).read_text(encoding="utf-8"))
    else:
        connection = {"url": os.environ.get("SONIC_URL", "http://127.0.0.1:8080"),
                      "api_key": os.environ["SONIC_API_KEY"], "machine": os.environ.get("SONIC_MACHINE", "demo-machine")}
    report_path = RESULTS / f"{args.run_id}-extraction-report.json"
    reports = json.loads(report_path.read_text(encoding="utf-8"))["results"] if report_path.exists() else []
    existing = {(r["program"], r["mode"]) for r in reports}
    for mode in (["batch", "migration"] if args.mode == "both" else [args.mode]):
        for name in args.programs or SPECS:
            if (name, mode) in existing:
                print(f"Skipping already reported {name} / {mode}", flush=True)
                continue
            report = await run_case(name, mode, args, connection)
            reports.append(report)
            write_report(args, reports)
            print(f"{name} {mode}: {report['status']}, coverage={report['coverage_pct']}%, fields={report['field_accuracy_pct']}%", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("programs", nargs="*", choices=list(SPECS))
    parser.add_argument("--mode", choices=["batch", "migration", "both"], default="both")
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--max-batches", type=int, default=100)
    parser.add_argument("--migration-seconds", type=int, default=0,
                        help="Soft per-migration time budget checked between batches; 0 means no time budget")
    parser.add_argument("--check-resume", action="store_true")
    parser.add_argument("--credentials", help="Local credential JSON; never included in reports")
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 500 or args.max_batches < 1:
        parser.error("batch size must be 1..500 and max batches positive")
    if args.migration_seconds < 0:
        parser.error("migration seconds cannot be negative")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.run_id):
        parser.error("run ID may contain letters, digits, dots, underscores and hyphens only")
    asyncio.run(main(args))
