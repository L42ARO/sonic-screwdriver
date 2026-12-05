"""Publish only aggregate metrics after a full unattended matrix has stopped.

Recheck caller destinations and captured drafts against fixtures. Never copy runtime
reports, credentials, screenshots, record payloads or job/session IDs into public data.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from extraction import ROOT, RESULTS, SPECS, fixtures, score


def exact_count(metrics):
    return metrics["matched_unique_records"] - len(metrics["differences"])


def finalize(run_id):
    supervisor = json.loads((RESULTS / f"{run_id}.supervisor.json").read_text())
    interrupted = supervisor["status"] == "stopped"
    if supervisor["status"] not in ("finished", "stopped") or not supervisor.get("children_stopped"):
        raise ValueError("Evaluation must finish all eight cases and stop its children before publishing")
    report_path = RESULTS / f"{run_id}-extraction-report.json"
    raw = report_path.read_bytes()
    report = json.loads(raw)
    required = {(program, mode) for program in SPECS for mode in ("batch", "migration")}
    if len(report["results"]) != 8 or {(r["program"], r["mode"]) for r in report["results"]} != required:
        raise ValueError("Expected exactly one result for every program and mode")
    if interrupted and sum(bool(r.get("interrupted_by_supervisor")) for r in report["results"]) != 1:
        raise ValueError("Stopped evaluation needs one explicitly recovered interrupted case")
    cases = []
    database = RESULTS / f"{run_id}-runtime/compute-box.db"
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for result in report["results"]:
            program, mode = result["program"], result["mode"]
            interrupted_case = bool(result.get("interrupted_by_supervisor"))
            if interrupted_case and (not interrupted or result["completed"] or result["status"] != "incomplete"
                                     or supervisor.get("active_case") != f"{program}/{mode}"):
                raise ValueError("Interrupted-case evidence disagrees with supervisor")
            if result["source_changed"]:
                raise ValueError(f"Source data changed for {program}/{mode}")
            expected = fixtures(program)
            destination = RESULTS / f"{run_id}-{program}-{mode}.jsonl"
            delivered = [json.loads(line) for line in destination.read_text().splitlines() if line.strip()] if destination.exists() else []
            metrics = score(expected, delivered, SPECS[program]["key"])
            for key in metrics:
                if metrics[key] != result[key]:
                    raise ValueError(f"Destination audit disagrees with report: {program}/{mode}/{key}")
            captured = []
            for job in result["jobs"]:
                row = db.execute("SELECT status,output,agent_state FROM jobs WHERE id=?", (job,)).fetchone()
                if row is None or (row[0] in ("running", "queued") and not interrupted_case):
                    raise ValueError("Missing or unfinished job in final report")
                data = json.loads(row[1] or "{}") if row[0] == "succeeded" else json.loads(row[2] or "{}")
                captured.extend(data.get("records", []))
            capture_metrics = score(expected, captured, SPECS[program]["key"])
            claimed = bool(result["completed"])
            source_complete = metrics["matched_unique_records"] == len(expected) and not metrics["invented_ids"]
            benchmark_complete = claimed and (mode == "batch" or source_complete)
            cases.append({
                "program": program, "mode": mode, "expected_records": len(expected),
                "requested_records": result["batch_size"] if mode == "batch" else None,
                "fields_per_record": len(expected[0]), "delivered_records": len(delivered),
                "matched_delivered_unique_records": metrics["matched_unique_records"],
                "correct_delivered_unique_records": exact_count(metrics),
                "correct_captured_unique_records": exact_count(capture_metrics),
                "coverage_pct": metrics["coverage_pct"],
                "delivered_field_accuracy_pct": metrics["field_accuracy_on_retrieved_pct"],
                "full_source_field_accuracy_pct": metrics["field_accuracy_pct"],
                "exact_record_accuracy_on_retrieved_pct": metrics["exact_record_accuracy_on_retrieved_pct"],
                "duplicate_deliveries": len(metrics["duplicate_deliveries"]),
                "invented_ids": len(metrics["invented_ids"]),
                "undelivered_captured_records": len(result["undelivered_captured_ids"]),
                "seconds": result["seconds"], "estimated_model_cost_usd": result["cost_usd"],
                "status": "completed" if benchmark_complete else "incomplete",
                "agent_claimed_complete": claimed,
                "false_completion": mode == "migration" and claimed and not source_complete,
                "failure_code": (result.get("error") or {}).get("code"),
                "resume_replay_verified": result["resume_replay_verified"],
                "evaluation_interrupted": interrupted_case,
            })
    first = report["results"][0]
    snapshot = {"date": supervisor["started_at"][:10], "source_run": run_id,
        "source_report_sha256": hashlib.sha256(raw).hexdigest(),
        "phase": "Full desktop rerun after partial-result delivery fix and foreground-input guard",
        "client": "Python", "model": first["model"], "reasoning": first["reasoning"],
        "repeats_per_case": 1, "batch_size": first["batch_size"],
        "evaluation_harness_interrupted": interrupted,
        "migration_budget_seconds": 0,
        "budget_note": "No ten-minute cutoff. Per-job execution limits, 1000-batch migration limit, $50 model cap and 24-hour supervisor limit apply.",
        "cases": cases}
    public = ROOT / "evals/benchmarks/latest.json"
    public.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    start, end = text.index("## Extraction performance"), text.index("## Quick start")
    lines = ["## Extraction performance", "",
        f"Latest desktop rerun: **{snapshot['date']}**, Python client, `{snapshot['model']}`, {snapshot['reasoning']} reasoning, one run per app and mode.",
        "These measure model/UI extraction, not relative SDK speed. Migration had no ten-minute cutoff; individual job limits still applied. Incomplete runs and incorrect completion claims remain visible.", "",
        "![Batch retrieval: correct unique records out of five requested, and throughput.](.github/benchmarks/batch-performance.svg)", "",
        "![Migration: correct unique records out of the entire source, and throughput.](.github/benchmarks/migration-performance.svg)", "",
        "| Program | Mode | Delivered / source | Correct entire records | Fields / retrieved | Outcome |",
        "|---|---|---:|---:|---:|---|"]
    for case in cases:
        outcome = "Incorrect completion claim" if case["false_completion"] else case["status"]
        if case["evaluation_interrupted"]:
            outcome = "Harness interrupted"
        elif case["mode"] == "batch" and case["matched_delivered_unique_records"] < case["requested_records"]:
            outcome = "Underfilled"
        fields = case["delivered_field_accuracy_pct"]
        accuracy = f"{fields:.2f}%" if fields is not None else "n/a"
        lines.append(f"| {case['program']} | {case['mode']} | {case['matched_delivered_unique_records']} / {case['expected_records']} | {case['correct_delivered_unique_records']} | {accuracy} | {outcome} |")
    lines += ["", "Batch requests asked for **five records**; their source coverage is not a request for full migration. Correct-record chart counts require every requested field to match. Field accuracy on retrieved records excludes missing records; the snapshot also reports full-source field accuracy, including missing records.", "",
        "A migration is reported complete only when the agent declares exhaustion and all source identities are present. The agent's `done` claim alone does not prove completeness. PermitVault covers the bounded range `PV-0000` through `PV-0999`, not an unknown archive.", "",
        "Captured drafts and caller-owned destinations were checked against the synthetic fixtures. Destination writes precede acknowledgment. These results establish current limitations; full migration reliability is still under development.", "",
        "See the [latest aggregate snapshot](evals/benchmarks/latest.json), [historical baseline](evals/benchmarks/2026-11-30-baseline.json), and [methodology](evals/benchmarks/README.md).", "", ""]
    if interrupted:
        lines[5:5] = ["**Harness interruption:** a Windows status-file sharing violation stopped the evaluator during PermitVault migration. Its saved destination is scored as incomplete; this is not a completed migration or a model-only failure. No desktop work was rerun during offline recovery.", ""]
    readme.write_text(text[:start] + "\n".join(lines) + text[end:], encoding="utf-8")
    from plot_benchmarks import render
    for mode in ("batch", "migration"):
        render(snapshot, mode)
    return snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("Invalid run ID")
    snapshot = finalize(args.run_id)
    print(f"Audited and rendered {len(snapshot['cases'])} aggregate results")
