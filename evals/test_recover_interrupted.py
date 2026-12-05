from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import recover_interrupted as recovery


class InterruptedRecoveryTests(unittest.TestCase):
    def test_scores_only_delivered_rows_and_audits_unfinished_drafts_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "test-runtime").mkdir()
            (root / "test.supervisor.json").write_text(json.dumps({"status": "stopped", "children_stopped": True,
                "active_case": "permitvault/migration", "finished_at": "2026-12-02T00:01:00+00:00"}))
            (root / "test-extraction-report.json").write_text('{"results":[],"migration_budget_seconds":0}')
            (root / "test-permitvault-migration.progress.json").write_text('{"session_id":"session","program":"permitvault","mode":"migration"}')
            records = [{"reference": "one", "value": "a"}, {"reference": "two", "value": "b"}]
            destination = root / "test-permitvault-migration.jsonl"
            original = json.dumps(records[0]) + "\n"
            destination.write_text(original)
            with closing(sqlite3.connect(root / "test-runtime/compute-box.db")) as db:
                db.executescript("CREATE TABLE jobs(id,status,created_at,started_at,output,agent_state,session_id); CREATE TABLE model_usage(job_id,cost_usd); CREATE TABLE job_steps(job_id);")
                for index, status in enumerate(("succeeded", "running")):
                    data = json.dumps({"records": [records[index]]})
                    db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)", (str(index), status,
                        "2026-12-02T00:00:00Z", "2026-12-02T00:00:00Z", data if index == 0 else None, data, "session"))
                    db.execute("INSERT INTO model_usage VALUES(?,?)", (str(index), .01))
                    db.execute("INSERT INTO job_steps VALUES(?)", (str(index),))
                db.commit()
            with patch.object(recovery, "RESULTS", root), patch.object(recovery, "fixtures", return_value=records), \
                 patch.object(recovery, "write_report") as write:
                recovery.recover("test")
            result = write.call_args.args[1][0]
            self.assertEqual(result["status"], "incomplete")
            self.assertFalse(result["completed"])
            self.assertTrue(result["interrupted_by_supervisor"])
            self.assertEqual(result["delivered_records"], 1)
            self.assertEqual(result["captured_unique_records"], 2)
            self.assertEqual(result["undelivered_captured_ids"], ["two"])
            self.assertEqual(result["seconds"], 60)
            self.assertEqual(result["cost_usd"], .02)
            self.assertEqual(result["steps"], 2)
            self.assertEqual(destination.read_text(), original)
