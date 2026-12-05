import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import finalize_benchmarks as finalizer
from extraction import score


class FinalizationTests(unittest.TestCase):
    def test_audits_destinations_and_does_not_publish_false_completion_or_record_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            results.mkdir()
            (root / "evals/benchmarks").mkdir(parents=True)
            (root / "README.md").write_text("Intro\n## Extraction performance\nold\n## Quick start\nstart\n")
            (results / "test.supervisor.json").write_text(json.dumps({"status": "finished",
                "children_stopped": True, "started_at": "2026-12-02T00:00:00Z"}))
            runtime = results / "test-runtime"
            runtime.mkdir()
            specs = {name: {"key": "id"} for name in ("dentasoft", "stockpilot", "ledgerdesk", "permitvault")}
            expected = [{"id": "private-record-one", "value": "secret payload"}, {"id": "private-record-two", "value": "other payload"}]
            reports = []
            with closing(sqlite3.connect(runtime / "compute-box.db")) as db:
                db.execute("CREATE TABLE jobs (id TEXT,status TEXT,output TEXT,agent_state TEXT)")
                for name in specs:
                    for mode in ("batch", "migration"):
                        job = f"{name}-{mode}"
                        db.execute("INSERT INTO jobs VALUES (?,?,?,?)", (job, "succeeded", json.dumps({"records": expected[:1]}), "{}"))
                        (results / f"test-{name}-{mode}.jsonl").write_text(json.dumps(expected[0]) + "\n")
                        reports.append(dict(score(expected, expected[:1], "id"), program=name, mode=mode,
                            source_changed=False, jobs=[job], completed=True, batch_size=5,
                            undelivered_captured_ids=[], seconds=10, cost_usd=.01,
                            resume_replay_verified=True, model="test-model", reasoning="low"))
                db.commit()
            (results / "test-extraction-report.json").write_text(json.dumps({"results": reports}))
            with patch.object(finalizer, "ROOT", root), patch.object(finalizer, "RESULTS", results), \
                 patch.object(finalizer, "SPECS", specs), patch.object(finalizer, "fixtures", return_value=expected), \
                 patch("plot_benchmarks.render") as render:
                snapshot = finalizer.finalize("test")
                self.assertEqual(render.call_count, 2)
                for case in snapshot["cases"]:
                    if case["mode"] == "migration":
                        self.assertTrue(case["false_completion"])
                        self.assertEqual(case["status"], "incomplete")
                    self.assertEqual(case["correct_delivered_unique_records"], 1)
                    self.assertEqual(case["delivered_field_accuracy_pct"], 100)
                    self.assertEqual(case["full_source_field_accuracy_pct"], 50)
                public = (root / "evals/benchmarks/latest.json").read_text()
                self.assertNotIn("private-record", public)
                self.assertNotIn("secret payload", public)
                self.assertIn("Incorrect completion claim", (root / "README.md").read_text())
                # An interrupted job can be audited only with explicit stopped-harness evidence.
                (results / "test.supervisor.json").write_text(json.dumps({"status": "stopped",
                    "children_stopped": True, "started_at": "2026-12-02T00:00:00Z", "active_case": "permitvault/migration"}))
                with self.assertRaisesRegex(ValueError, "explicitly recovered"):
                    finalizer.finalize("test")
                reports[-1].update(interrupted_by_supervisor=True, completed=False, status="incomplete")
                (results / "test-extraction-report.json").write_text(json.dumps({"results": reports}))
                with closing(sqlite3.connect(runtime / "compute-box.db")) as db:
                    db.execute("UPDATE jobs SET status='running',agent_state=? WHERE id='permitvault-migration'",
                               (json.dumps({"records": expected[:1]}),))
                    db.commit()
                recovered = finalizer.finalize("test")
                self.assertTrue(recovered["evaluation_harness_interrupted"])
                self.assertTrue(recovered["cases"][-1]["evaluation_interrupted"])
                # A changed destination must block publication, even if its shape is valid.
                (results / "test-dentasoft-batch.jsonl").write_text("")
                with self.assertRaisesRegex(ValueError, "Destination audit"):
                    finalizer.finalize("test")

    def test_refuses_running_supervisor(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "test.supervisor.json").write_text('{"status":"running"}')
            with patch.object(finalizer, "RESULTS", path):
                with self.assertRaisesRegex(ValueError, "finish all eight"):
                    finalizer.finalize("test")
