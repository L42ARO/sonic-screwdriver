"""Check published aggregates against fixture sizes without model/desktop access."""
import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class BenchmarkSnapshotTests(unittest.TestCase):
    def test_coverage_denominators_and_capture_delivery_counts(self):
        snapshot = json.loads((ROOT / "evals/benchmarks/2026-11-30-baseline.json").read_text())
        files = {"dentasoft": "patients.seed.json", "stockpilot": "stockpilot.seed.json",
                 "ledgerdesk": "ledgerdesk.seed.json", "permitvault": "permitvault.seed.json"}
        self.assertEqual(len(snapshot["cases"]), 8)
        self.assertEqual(len({(r["program"], r["mode"]) for r in snapshot["cases"]}), 8)
        self.assertIn("before", snapshot["phase"].lower())
        for row in snapshot["cases"]:
            records = json.loads((ROOT / "test-target" / row["program"] / files[row["program"]]).read_text())
            if row["program"] == "stockpilot":
                records = records["products"]
            self.assertEqual(row["expected_records"], len(records))
            self.assertEqual(row["fields_per_record"], len(records[0]))
            denominator = row["requested_records"] if row["mode"] == "batch" else len(records)
            self.assertLessEqual(0, row["correct_delivered_unique_records"])
            self.assertLessEqual(row["correct_delivered_unique_records"], row["correct_captured_unique_records"])
            self.assertLessEqual(row["correct_captured_unique_records"], denominator)
            self.assertLessEqual(row["correct_delivered_unique_records"], row["delivered_records"])
            self.assertGreater(row["seconds"], 0)
            if row["mode"] == "migration" and row["status"] == "completed":
                self.assertEqual(row["correct_delivered_unique_records"], len(records))

    def test_readme_embeds_valid_charts_and_separates_post_fix_checks(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for mode in ("batch", "migration"):
            relative = f".github/benchmarks/{mode}-performance.svg"
            self.assertIn(relative, readme)
            self.assertTrue(ET.parse(ROOT / relative).getroot().tag.endswith("svg"))
        if (ROOT / "evals/benchmarks/latest.json").exists():
            self.assertIn("Latest desktop rerun", readme)
            latest = json.loads((ROOT / "evals/benchmarks/latest.json").read_text())
            self.assertEqual(len(latest["cases"]), 8)
            for case in latest["cases"]:
                self.assertLessEqual(case["correct_delivered_unique_records"], case["matched_delivered_unique_records"])
                if case["mode"] == "migration" and case["status"] == "completed":
                    self.assertEqual(case["matched_delivered_unique_records"], case["expected_records"])
                if case["false_completion"]:
                    self.assertEqual(case["status"], "incomplete")
        else:
            self.assertIn("has **not** been rerun", readme)
            self.assertIn("Post-fix DentaSoft desktop check", readme)
