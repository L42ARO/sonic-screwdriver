"""Live DentaSoft failure-delivery check: disconnect an owned test agent after capture.

Uses the real model, desktop app, local-agent, backend and Python SDK. The evaluator
alone reads ground truth. No fixture record is supplied as extraction output.
"""
import argparse
import asyncio
import json
import re
from pathlib import Path
import sqlite3
import subprocess
import time

import extraction


async def disconnect_after_capture(args):
    manifest = extraction.RESULTS / f"{args.run_id}-dentasoft-migration.progress.json"
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline:
        if manifest.exists():
            session = json.loads(manifest.read_text(encoding="utf-8")).get("session_id")
            if session:
                with sqlite3.connect(Path(args.database).resolve().as_uri() + "?mode=ro", uri=True) as db:
                    row = db.execute("SELECT id,agent_state FROM jobs WHERE session_id=? AND status='running' ORDER BY created_at DESC LIMIT 1", (session,)).fetchone()
                if row:
                    records = json.loads(row[1]).get("records", [])
                    if records:
                        # Restrict interruption to the explicitly supplied agent PID.
                        command = (f"$agent = Get-Process -Id {args.agent_pid} -ErrorAction Stop; "
                                   "if ($agent.ProcessName -ne 'SonicScrew-Local-Agent') { exit 3 }; "
                                   f"Stop-Process -Id {args.agent_pid} -ErrorAction Stop")
                        subprocess.run(["powershell", "-NoProfile", "-Command", command],
                                       check=True, capture_output=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        evidence = {"fault": "agent_disconnected_after_durable_capture", "session_id": session,
                                    "job_id": row[0], "captured_before_disconnect": len(records), "agent_pid": args.agent_pid}
                        path = extraction.RESULTS / f"{args.run_id}-fault.json"
                        path.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
                        print(f"Disconnected test agent after {len(records)} record(s) were saved in {row[0]}.", flush=True)
                        return
        await asyncio.sleep(0.1)
    raise RuntimeError("No durable capture appeared within the live test's time limit")


async def main(args):
    args.programs = ["dentasoft"]
    args.mode, args.batch_size, args.max_batches = "migration", 5, 1
    args.migration_seconds, args.check_resume = 300, True
    evaluator = asyncio.create_task(extraction.main(args))
    interruption = asyncio.create_task(disconnect_after_capture(args))
    try:
        done, _ = await asyncio.wait([evaluator, interruption], return_when=asyncio.FIRST_COMPLETED)
        if evaluator in done and not interruption.done():
            await evaluator
            raise RuntimeError("Desktop job ended before the planned disconnect; inspect the saved report")
        await interruption
        await asyncio.wait_for(evaluator, timeout=180)
        path = extraction.RESULTS / f"{args.run_id}-extraction-report.json"
        result = json.loads(path.read_text(encoding="utf-8"))["results"][0]
        checks = {
            "failed_job_remains_incomplete": result["status"] == "incomplete",
            "captured_record_reached_sdk_destination": result["delivered_records"] >= 1,
            "no_saved_records_stranded": result["undelivered_captured_ids"] == [],
            "all_delivered_fields_match_source": result["field_accuracy_on_retrieved_pct"] == 100,
            "partial_replayed_before_ack": result["resume_replay_verified"],
        }
        with sqlite3.connect(Path(args.database).resolve().as_uri() + "?mode=ro", uri=True) as db:
            job = db.execute("SELECT status,partial_acknowledged FROM jobs WHERE id=?", (result["jobs"][0],)).fetchone()
            session = db.execute("SELECT sequence,status FROM execution_sessions WHERE id=?", (result["session_id"],)).fetchone()
        checks["failed_output_acknowledged"] = bool(job[1]) and job[0] == "failed"
        checks["failed_checkpoint_not_advanced"] = session == (0, "active")
        result_path = extraction.RESULTS / f"{args.run_id}-checks.json"
        result_path.write_text(json.dumps(checks, indent=2), encoding="utf-8")
        print(json.dumps(checks, indent=2), flush=True)
        if not all(checks.values()):
            raise RuntimeError("Live partial delivery check failed; inspect its reports")
    finally:
        for task in (interruption, evaluator):
            if not task.done():
                task.cancel()
        await asyncio.gather(interruption, evaluator, return_exceptions=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--agent-pid", type=int, required=True)
    parser.add_argument("--run-id", required=True)
    arguments = parser.parse_args()
    if arguments.agent_pid <= 0 or not re.fullmatch(r"[A-Za-z0-9_.-]+", arguments.run_id):
        parser.error("provide a positive owned agent PID and a simple run ID")
    if not Path(arguments.database).is_file():
        parser.error("evaluation database does not exist")
    asyncio.run(main(arguments))
