"""An operation: a typed, documented function that the agent carries out.

The function's signature is the input, its return type is the output, and its docstring
is the description (first paragraph) plus the agent's instructions (the rest). The body
is never run.
"""
from __future__ import annotations

import copy
import functools
import inspect
import typing
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Generic, ParamSpec, TypeVar

from pydantic import TypeAdapter, ValidationError, create_model

from sonic_screwdriver.errors import SonicError

if TYPE_CHECKING:
    from sonic_screwdriver.client import Sonic, Step
    from sonic_screwdriver.extraction import Batch, Migration

P = ParamSpec("P")
R = TypeVar("R")


class Operation(Generic[P, R]):
    def __init__(self, sonic: Sonic, fn: Callable[P, Awaitable[R]]):
        functools.update_wrapper(self, fn)
        self.sonic = sonic
        self.name = fn.__name__
        self.description, self.instructions = _read_docstring(fn)
        self.signature = inspect.signature(fn)
        hints = typing.get_type_hints(fn, include_extras=True)
        if "return" not in hints:
            raise TypeError(f"{self.name}: needs a return type, it is the operation's output")
        self.input = create_model(
            f"{self.name}_input",
            **{
                name: (hints[name], ... if p.default is p.empty else p.default)
                for name, p in self.signature.parameters.items()
            },
        )
        self.output = TypeAdapter(hints["return"])
        self.options: dict[str, Any] = {}

    def definition(self) -> dict[str, Any]:
        """The JSON the compute-box stores for this operation."""
        return {
            "name": self.name,
            "description": self.description,
            "instructions": "\n\n".join(filter(None, [self.sonic.context, self.instructions])),
            "input": self.input.model_json_schema(),
            "output": self.output.json_schema(),
        }

    def with_options(
        self,
        *,
        machine: str | None = None,
        idempotency_key: str | None = None,
        on_step: Callable[[Step], None] | None = None,
    ) -> Operation[P, R]:
        """The same operation with per-call options, e.g. an idempotency key for a write."""
        op = copy.copy(self)
        op.options = {"machine": machine, "idempotency_key": idempotency_key, "on_step": on_step}
        return op

    async def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        payload = self._payload(*args, **kwargs)
        output, job_id = await self.sonic.run_job(self.name, payload, **self.options)
        return self._validate(output, job_id)

    def _payload(self, *args, **kwargs):
        try:
            arguments = self.signature.bind(*args, **kwargs).arguments
            payload = self.input(**arguments).model_dump(mode="json")
        except (TypeError, ValidationError) as e:
            raise SonicError("invalid_input", f"{self.name}: {e}") from e
        return payload

    def _validate(self, output, job_id):
        try:
            return self.output.validate_python(output)
        except ValidationError as e:
            raise SonicError("output_invalid", f"{self.name}: {e}", job_id) from e

    def _batch_options(self, limit, key, instruction):
        if self.output.json_schema().get("type") != "array":
            raise SonicError("invalid_input", "batch operations must return a list of records")
        if (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500
                or not isinstance(key, str) or not key.strip()
                or not isinstance(instruction, str) or len(instruction.encode("utf-8")) > 16000):
            raise SonicError("invalid_input", "limit must be 1..500, key a nonblank identity field, and instruction a string up to 16000 UTF-8 bytes")
        return {"limit": limit, "key": key, "instruction": instruction}

    async def batch(self, *args, limit: int, key: str, instruction: str = "", **kwargs) -> Batch[R]:
        """Extract up to limit records in one job, with an independent scratchpad."""
        from sonic_screwdriver.extraction import Batch
        options = self._batch_options(limit, key, instruction)
        try:
            output, job_id = await self.sonic.run_job(self.name, self._payload(*args, **kwargs), batch=options, **self.options)
        except SonicError as error:
            if not error.partial_records:
                raise
            return Batch(self._validate(error.partial_records, error.job_id), error.job_id,
                         False, error.message, error=error)
        return Batch(self._validate(output["records"], job_id), job_id, output["done"], output["reason"])

    async def recover_batch(self, job_id: str) -> Batch[R]:
        """Recover a completed job's saved records without executing the UI again."""
        from sonic_screwdriver.extraction import Batch
        data = (await self.sonic._request("GET", f"/v1/jobs/{job_id}")).json()
        job = data["job"]
        if job["project"] != self.sonic.project or job["operation"] != self.name or not job.get("batch"):
            raise SonicError("invalid_input", "job does not belong to this batch operation", job_id)
        if job["status"] not in ("succeeded", "failed", "cancelled"):
            raise SonicError("job_not_ready", "job is still running; reconnect to its event stream", job_id)
        failure = None
        if job["status"] == "succeeded":
            output = job["output"]
        else:
            info = data.get("error") or {"code": job["status"], "message": "job did not finish"}
            failure = SonicError(info["code"], info["message"], job_id, partial_records=data.get("partial_records"))
            if not failure.partial_records:
                raise failure
            output = {"records": failure.partial_records, "done": False, "reason": failure.message}

        async def acknowledge():
            body = {"job_id": job_id}
            if failure:
                body["partial"] = True
            await self.sonic._request("POST", f"/v1/sessions/{job['session_id']}/ack", json=body)

        return Batch(self._validate(output["records"], job_id), job_id, output["done"], output["reason"],
                     acknowledge if job.get("session_id") else None, error=failure)

    async def migrate(self, *args, batch_size: int, key: str, instruction: str = "",
                      max_batches: int = 1000, **kwargs) -> Migration[R]:
        """Create a resumable extraction session; jobs start as batches are requested."""
        from sonic_screwdriver.extraction import Migration
        batch = self._batch_options(batch_size, key, instruction)
        if isinstance(max_batches, bool) or not isinstance(max_batches, int) or max_batches < 1:
            raise SonicError("invalid_input", "max_batches must be a positive integer")
        response = await self.sonic._request("POST", f"/v1/projects/{self.sonic.project}/operations/{self.name}/sessions",
            json={"machine": self.options.get("machine") or self.sonic.machine,
                  "input": self._payload(*args, **kwargs), "batch": batch})
        return Migration(self.sonic, response.json(), self.output, max_batches=max_batches,
                         on_step=self.options.get("on_step"))


def _read_docstring(fn: Callable) -> tuple[str, str]:
    doc = inspect.getdoc(fn)
    if not doc:
        raise TypeError(f"{fn.__name__}: needs a docstring, it is the agent's instructions")
    first, _, rest = doc.partition("\n\n")
    description = " ".join(first.split())
    return description, rest.strip() or description
