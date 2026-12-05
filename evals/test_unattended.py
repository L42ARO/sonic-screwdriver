import argparse
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import unattended


class SupervisorTests(unittest.TestCase):
    def test_status_replace_retries_windows_reader_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status.json"
            original = Path.replace
            attempts = []
            def replace(source, target):
                attempts.append(source)
                if len(attempts) < 3:
                    raise PermissionError("Windows sharing violation")
                return original(source, target)
            with patch.object(Path, "replace", replace), patch.object(unattended.time, "sleep"):
                unattended.write_json(path, {"status": "running"})
            self.assertEqual(len(attempts), 3)
            self.assertEqual(json.loads(path.read_text()), {"status": "running"})

    def test_all_cases_continue_and_children_are_stopped_even_after_runner_error(self):
        for fail_first in (False, True):
            with self.subTest(fail_first=fail_first), tempfile.TemporaryDirectory() as directory:
                results = Path(directory)
                children, reports = [], []

                class Child:
                    def __init__(self, command, **kwargs):
                        self.pid = len(children) + 100
                        self.returncode = None if len(children) < 2 else 0
                        if len(children) == 0:
                            runtime = Path(kwargs["env"]["SONIC_EVAL_DATA_DIR"])
                            (runtime / "credentials.json").write_text(json.dumps({
                                "url": "http://127.0.0.1:8091", "api_key": "fake",
                                "machine_token": "fake", "machine": "eval"}))
                        elif len(children) >= 2:
                            if fail_first and len(children) == 2:
                                self.returncode = 1
                            else:
                                reports.append({"completed": True})
                            (results / "test-extraction-report.json").write_text(json.dumps({"results": reports}))
                        else:
                            if kwargs["env"]["SONIC_MACHINE"] != "eval":
                                raise AssertionError("Agent must use its token's machine name")
                        children.append(self)

                    def poll(self):
                        return self.returncode

                    def terminate(self):
                        self.returncode = -1

                    def wait(self, **kwargs):
                        return self.returncode

                args = argparse.Namespace(run_id="test", box="fake.exe", agent="fake-agent.exe",
                    budget_usd=50, max_hours=24, max_batches=1000)
                probe = MagicMock()
                probe.__enter__.return_value.connect_ex.return_value = 1
                def response(*args, **kwargs):
                    return io.BytesIO(json.dumps({"machines": [{"name": "eval", "online": True}]}).encode())
                with patch.object(unattended, "RESULTS", results), \
                     patch.object(unattended.socket, "socket", return_value=probe), \
                     patch.object(unattended.subprocess, "Popen", Child), \
                     patch.object(unattended.urllib.request, "urlopen", side_effect=response), \
                     patch("extraction.stop_target") as stop:
                    unattended.supervise(args)
                state = json.loads((results / "test.supervisor.json").read_text())
                self.assertEqual(len(state["cases"]), 8)
                self.assertEqual(len(children), 10)
                self.assertTrue(state["children_stopped"])
                self.assertEqual(stop.call_count, 4)
                self.assertEqual(state["status"], "finished_with_runner_errors" if fail_first else "finished")

    def test_stop_file_records_cancellation_without_launching_children(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory)
            (results / "test.stop").touch()
            args = argparse.Namespace(run_id="test", budget_usd=50, max_hours=24, max_batches=1000)
            probe = MagicMock()
            probe.__enter__.return_value.connect_ex.return_value = 1
            with patch.object(unattended, "RESULTS", results), \
                 patch.object(unattended.socket, "socket", return_value=probe), \
                 patch.object(unattended.subprocess, "Popen") as launch, \
                 patch("extraction.stop_target"):
                unattended.supervise(args)
            launch.assert_not_called()
            state = json.loads((results / "test.supervisor.json").read_text())
            self.assertEqual(state["status"], "stopped")
            self.assertIn("Stop file", state["error"])
            self.assertTrue(state["children_stopped"])
