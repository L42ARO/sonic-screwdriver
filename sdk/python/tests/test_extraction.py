import json
import unittest
import httpx
from pydantic import BaseModel
from sonic_screwdriver import Sonic, SonicError


class Record(BaseModel):
    reference: str
    value: int


class ExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.state = {"id": "ses_1", "project": "test", "operation": "read", "status": "active"}
        self.completed = False
        self.failure = False
        self.partial_acked = False
        self.records = [{"reference": "r1", "value": 3}]
        self.active_job = "job_1"
        def handle(request):
            payload = json.loads(request.content) if request.content else None
            self.calls.append((request.method, request.url.path, payload))
            path = request.url.path
            if path.endswith("/sessions") or (path == "/v1/sessions/ses_1" and request.method == "GET"):
                return httpx.Response(200, json=self.state)
            if path.endswith("/next"):
                if payload.get("retry"):
                    self.failure, self.partial_acked, self.active_job = False, False, "job_2"
                return httpx.Response(202, json={"job_id": self.active_job, "partial_acknowledged": self.partial_acked})
            if path.endswith("/ack"):
                if payload.get("partial"):
                    self.partial_acked = True
                    return httpx.Response(200, json={"acknowledged": True})
                self.completed = True
                self.state["status"] = "completed"
                return httpx.Response(200, json={"acknowledged": True})
            output = {"records": self.records, "done": True, "reason": "end visible"}
            if path == f"/v1/jobs/{self.active_job}" and request.method == "GET":
                return httpx.Response(200, json={"job": {"project": "test", "operation": "read", "batch": {"limit": 2},
                    "status": "failed" if self.failure else "succeeded", "output": output, "session_id": "ses_1"},
                    "error": {"code": "agent_gave_up", "message": "stopped after saving"}, "partial_records": self.records})
            if self.failure:
                data = {"job_id": self.active_job, "error": {"code": "agent_gave_up", "message": "stopped after saving"},
                        "partial_records": self.records}
                return httpx.Response(200, text="event: failed\ndata: " + json.dumps(data) + "\n\n")
            return httpx.Response(200, text="event: succeeded\ndata: " + json.dumps({"job_id": "job_1", "output": output}) + "\n\n", headers={"content-type": "text/event-stream"})
        self.sonic = Sonic("test", machine="desk", url="http://test")
        self.sonic._http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handle))
        @self.sonic.operation
        async def read() -> list[Record]:
            """Read records from the register."""
        self.operation = read

    async def asyncTearDown(self):
        await self.sonic.aclose()

    async def test_batch_is_one_job_not_a_session(self):
        batch = await self.operation.batch(limit=10, key="reference", instruction="most recent")
        self.assertEqual(batch.records[0].value, 3)
        self.assertEqual(self.calls[0][2]["batch"]["limit"], 10)
        self.assertFalse(any("sessions" in path for _, path, _ in self.calls))

    async def test_delivery_requires_ack_and_resume_replays_pending(self):
        migration = await self.operation.migrate(batch_size=2, key="reference")
        batch = await anext(migration)
        self.assertIsInstance(batch.records[0], Record)
        with self.assertRaises(SonicError) as raised:
            await anext(migration)
        self.assertEqual(raised.exception.code, "batch_unacknowledged")
        resumed = await self.sonic.resume(migration.id)
        replay = await anext(resumed)
        self.assertEqual(replay.job_id, batch.job_id)
        self.assertFalse(self.completed)
        await replay.ack()
        await replay.ack()
        self.assertEqual(sum(path.endswith("/ack") for _, path, _ in self.calls), 1)
        with self.assertRaises(StopAsyncIteration):
            await anext(resumed)

    async def test_invalid_limits_and_wrong_project_are_rejected(self):
        for limit in (0, 501, True):
            with self.assertRaises(SonicError):
                await self.operation.batch(limit=limit, key="reference")
        with self.assertRaises(SonicError):
            await self.operation.batch(limit=5, key="reference", instruction="é" * 8001)
        self.state["project"] = "other"
        with self.assertRaises(SonicError):
            await self.sonic.resume("ses_1")

    async def test_failed_batch_returns_saved_records_with_original_error(self):
        self.failure = True
        batch = await self.operation.batch(limit=5, key="reference")
        self.assertTrue(batch.partial)
        self.assertFalse(batch.done)
        self.assertIsInstance(batch.records[0], Record)
        self.assertEqual(batch.records[0].reference, "r1")
        self.assertEqual(batch.error.code, "agent_gave_up")

    async def test_partial_delivery_replays_then_requires_explicit_retry(self):
        self.failure = True
        migration = await self.operation.migrate(batch_size=5, key="reference")
        batch = await anext(migration)
        self.assertTrue(batch.partial)
        with self.assertRaises(SonicError) as unacked:
            await anext(migration)
        self.assertEqual(unacked.exception.code, "batch_unacknowledged")
        resumed = await self.sonic.resume(migration.id)
        replay = await anext(resumed)
        self.assertEqual(replay.records, batch.records)
        self.assertEqual(replay.job_id, batch.job_id)
        await replay.ack()
        await replay.ack()
        self.assertFalse(self.completed)
        self.assertEqual(self.state["status"], "active")
        with self.assertRaises(SonicError) as failure:
            await anext(resumed)
        self.assertEqual(failure.exception.code, "agent_gave_up")
        again = await self.sonic.resume(migration.id)
        with self.assertRaises(SonicError):
            await anext(again)  # delivered partial is not presented as a new batch
        await again.retry()
        retried = await anext(again)
        self.assertFalse(retried.partial)
        self.assertEqual(retried.job_id, "job_2")
        await retried.ack()
        self.assertTrue(self.completed)

    async def test_recover_existing_failed_job_without_submitting_work(self):
        self.failure = True
        batch = await self.operation.recover_batch("job_1")
        self.assertTrue(batch.partial)
        self.assertEqual(batch.records[0].value, 3)
        self.assertEqual([(method, path) for method, path, _ in self.calls], [("GET", "/v1/jobs/job_1")])

    async def test_empty_or_invalid_partial_does_not_become_a_valid_batch(self):
        self.failure = True
        self.records = []
        with self.assertRaises(SonicError) as empty:
            await self.operation.batch(limit=5, key="reference")
        self.assertEqual(empty.exception.code, "agent_gave_up")
        self.records = [{"reference": "r1"}]
        with self.assertRaises(SonicError) as invalid:
            await self.operation.batch(limit=5, key="reference")
        self.assertEqual(invalid.exception.code, "output_invalid")
