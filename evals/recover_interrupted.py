"""Score an interrupted migration from durable evidence, without desktop/API work."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from extraction import RESULTS, SPECS, fixtures, normalized, score, write_report
from unattended import write_json


def recover(run_id):
    state = json.loads((RESULTS / f"{run_id}.supervisor.json").read_text())
    if state["status"] != "stopped" or not state.get("children_stopped"):
        raise ValueError("Recovery requires a stopped supervisor with children cleaned up")
    program, mode = state["active_case"].split("/")
    if mode != "migration":
        raise ValueError("Offline recovery currently supports migration sessions")
    path = RESULTS / f"{run_id}-extraction-report.json"
    report = json.loads(path.read_text())
    if any(r["program"] == program and r["mode"] == mode for r in report["results"]):
        raise ValueError("Interrupted case is already reported")
    manifest = RESULTS / f"{run_id}-{program}-{mode}.progress.json"
    result = json.loads(manifest.read_text())
    destination = RESULTS / f"{run_id}-{program}-{mode}.jsonl"
    delivered = [json.loads(line) for line in destination.read_text().splitlines() if line.strip()] if destination.exists() else []
    database = RESULTS / f"{run_id}-runtime/compute-box.db"
    captured, job_ids, cost, steps = [], [], 0, 0
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,status,created_at,started_at,output,agent_state FROM jobs WHERE session_id=? ORDER BY created_at", (result["session_id"],)).fetchall()
        if not rows:
            raise ValueError("No persisted jobs for interrupted session")
        for job, status, created, started, output, agent_state in rows:
            job_ids.append(job)
            data = json.loads((output if status == "succeeded" else agent_state) or "{}")
            captured.extend(data.get("records", []))
            cost += db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM model_usage WHERE job_id=?", (job,)).fetchone()[0]
            steps += db.execute("SELECT COUNT(*) FROM job_steps WHERE job_id=?", (job,)).fetchone()[0]
    expected, key = fixtures(program), SPECS[program]["key"]
    result.update(score(expected, delivered, key))
    capture = score(expected, captured, key)
    delivered_ids = {normalized(r.get(key, "")) for r in delivered}
    elapsed = (datetime.fromisoformat(state["finished_at"]) - datetime.fromisoformat((rows[0][3] or rows[0][2]).replace("Z", "+00:00"))).total_seconds()
    result.update(status="incomplete", completed=False, interrupted_by_supervisor=True,
        error={"code": "supervisor_interrupted", "message": "Evaluation supervisor stopped on a Windows status-file sharing violation; partial destination scored offline without rerunning the desktop."},
        jobs=job_ids, seconds=round(elapsed, 2), cost_usd=cost, steps=steps,
        records_per_minute=round(60 * len(delivered) / elapsed, 2),
        captured_unique_records=len({normalized(r.get(key, "")) for r in captured}),
        captured_matched_unique_records=capture["matched_unique_records"],
        captured_invented_ids=capture["invented_ids"], captured_coverage_pct=capture["coverage_pct"],
        undelivered_captured_ids=sorted({r[key] for r in captured if normalized(r.get(key, "")) not in delivered_ids}))
    write_json(manifest, result)
    report["results"].append(result)
    write_report(argparse.Namespace(run_id=run_id, migration_seconds=report["migration_budget_seconds"]), report["results"])
    print(f"Recovered {program}/{mode}: {len(delivered)} destination records; scope remains incomplete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("Invalid run ID")
    recover(args.run_id)
