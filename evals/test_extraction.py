import unittest
import argparse
import json
from pathlib import Path
import tempfile
from unittest.mock import AsyncMock, Mock, patch
from pydantic import create_model
from sonic_screwdriver import Batch, SonicError
import extraction
from extraction import score, fixtures


class ScoringTests(unittest.TestCase):
    def test_missing_records_count_against_field_accuracy(self):
        expected = [{"id": "a", "value": "one"}, {"id": "b", "value": "two"}]
        result = score(expected, [expected[0]], "id")
        self.assertEqual(result["coverage_pct"], 50)
        self.assertEqual(result["field_accuracy_pct"], 50)
        self.assertEqual(result["field_accuracy_on_retrieved_pct"], 100)
        self.assertEqual(result["missing_ids"], ["b"])

    def test_duplicates_inventions_and_missing_blank_are_not_hidden(self):
        result = score([{"id": "a", "blank": ""}], [{"id": "a"}, {"id": "a"}, {"id": "fake"}], "id")
        self.assertEqual(result["duplicate_deliveries"], ["a"])
        self.assertEqual(result["invented_ids"], ["fake"])
        self.assertEqual(result["exact_record_accuracy_pct"], 0)
        self.assertEqual(result["field_accuracy_pct"], 50)

    def test_all_four_ground_truth_datasets_self_score(self):
        for name, key, count in (("dentasoft", "id", 12), ("stockpilot", "sku", 46),
                                 ("ledgerdesk", "id", 384), ("permitvault", "reference", 72)):
            rows = fixtures(name)
            result = score(rows, rows, key)
            self.assertEqual(result["expected_records"], count)
            self.assertEqual(result["exact_record_accuracy_pct"], 100)
            self.assertEqual(result["field_accuracy_pct"], 100)


class FailedDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_job_record_is_written_and_counted_for_both_modes(self):
        expected = fixtures("dentasoft")
        model = create_model("RecoveredPatient", **{k: (type(v), ...) for k, v in expected[0].items()})
        for mode in ("batch", "migration"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                failure = SonicError("agent_gave_up", "stopped after saving", "job_saved", partial_records=[expected[0]])
                partial = Batch([model(**expected[0])], "job_saved", False, failure.message, error=failure)
                details = {"job": {"status": "failed", "output": None, "steps": 1, "cost_usd": 0.01},
                           "partial_records": [expected[0]]}
                project = Mock()
                project._request = AsyncMock(return_value=Mock(json=lambda: details))
                project.aclose = AsyncMock()
                operation = Mock()
                operation.batch = AsyncMock(return_value=partial)
                class Migration:
                    id = "ses_saved"
                    async def __anext__(self):
                        return partial
                operation.migrate = AsyncMock(return_value=Migration())
                process = Mock()
                process.poll.return_value = None
                args = argparse.Namespace(run_id=mode, batch_size=5, max_batches=10,
                                          migration_seconds=0, check_resume=False)
                with patch.object(extraction, "RESULTS", Path(directory)), \
                     patch.object(extraction, "setup", AsyncMock(return_value=(project, operation, expected))), \
                     patch.object(extraction, "start_target", return_value=process), \
                     patch.object(extraction.asyncio, "sleep", AsyncMock()):
                    report = await extraction.run_case("dentasoft", mode, args, {})
                path = Path(directory) / f"{mode}-dentasoft-{mode}.jsonl"
                self.assertEqual([json.loads(line) for line in path.read_text().splitlines()], [expected[0]])
                self.assertEqual(report["delivered_records"], 1)
                self.assertEqual(report["captured_unique_records"], 1)
                self.assertEqual(report["undelivered_captured_ids"], [])
                self.assertEqual(report["coverage_pct"], 8.33)
                self.assertEqual(report["field_accuracy_on_retrieved_pct"], 100)
                self.assertEqual(report["status"], "incomplete")
                self.assertEqual(report["error"]["code"], "agent_gave_up")
                self.assertFalse(report["completed"])
                if mode == "migration":
                    self.assertTrue(partial.acknowledged)
