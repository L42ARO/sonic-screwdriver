"""Bounded batches and acknowledged, resumable migration sessions."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Generic, TypeVar

from pydantic import ValidationError

from sonic_screwdriver.errors import SonicError

T = TypeVar("T")


@dataclass
class Batch(Generic[T]):
    records: T
    job_id: str
    done: bool
    reason: str
    _ack: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)
    acknowledged: bool = False
    error: SonicError | None = None

    @property
    def partial(self) -> bool:
        return self.error is not None

    async def ack(self):
        """Call after a durable destination write. Delivery is at least once."""
        if not self.acknowledged:
            if self._ack:
                await self._ack()
            self.acknowledged = True


class Migration(Generic[T]):
    def __init__(self, sonic, data, adapter=None, *, max_batches=1000, on_step=None):
        if isinstance(max_batches, bool) or not isinstance(max_batches, int) or max_batches < 1:
            raise SonicError("invalid_input", "max_batches must be a positive integer")
        self.sonic, self.id, self.adapter = sonic, data["id"], adapter
        self.max_batches, self.delivered = max_batches, 0
        self.previous: Batch[T] | None = None
        self.on_step = on_step
        self._retry = False

    def __aiter__(self) -> Migration[T]:
        return self

    async def retry(self):
        """Explicitly retry a failed job from the last acknowledged checkpoint.

        Save and acknowledge any delivered partial batch first. The failed job's
        navigation state is not committed. Destination writes must tolerate rereads.
        """
        self._retry = True

    async def __anext__(self) -> Batch[T]:
        if self.previous is not None:
            if not self.previous.acknowledged:
                raise SonicError("batch_unacknowledged", "save and acknowledge the previous batch before continuing")
            if self.previous.done:
                raise StopAsyncIteration
            if self.previous.error is not None and not self._retry:
                raise self.previous.error
        data = (await self.sonic._request("GET", f"/v1/sessions/{self.id}")).json()
        if data["status"] == "completed":
            raise StopAsyncIteration
        if self.delivered >= self.max_batches:
            raise SonicError("migration_limit", f"reached {self.max_batches} batches; session {self.id} remains resumable")
        response = await self.sonic._request("POST", f"/v1/sessions/{self.id}/next", json={"retry": self._retry})
        self._retry = False
        job_id = response.json()["job_id"]
        failure = None
        try:
            output = await self.sonic.follow_job(job_id, on_step=self.on_step)
        except SonicError as error:
            if not error.partial_records or response.json().get("partial_acknowledged"):
                raise
            failure = error
            output = {"records": error.partial_records, "done": False, "reason": error.message}
        try:
            records = self.adapter.validate_python(output["records"]) if self.adapter else output["records"]
        except ValidationError as e:
            raise SonicError("output_invalid", str(e), job_id) from e

        async def acknowledge():
            body = {"job_id": job_id}
            if failure is not None:
                body["partial"] = True
            await self.sonic._request("POST", f"/v1/sessions/{self.id}/ack", json=body)

        self.previous = Batch(records, job_id, output["done"], output["reason"], acknowledge, error=failure)
        self.delivered += 1
        return self.previous
