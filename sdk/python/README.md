# sonic-screwdriver (Python SDK)

```sh
pip install sonicscrew
```

The package is `sonicscrew`; the module you import is `sonic_screwdriver`. Set
`SONIC_URL` (default `https://app.sonicscrew.click`) and `SONIC_API_KEY` (from the
dashboard's API keys page).

> Prototype (0.x): the API may change between minor versions.

## Project programs and machine installations

```python
from sonic_screwdriver import Sonic, Machine, InstalledProgram, Program

front_desk = Machine("dentist-front-desk", programs={
    "dentasoft": InstalledProgram(
        executable=r"C:\Program Files\DentaSoft\DentaSoft.exe",
        window_title_contains="DentaSoft",
        args=[],
        working_directory=r"C:\Program Files\DentaSoft",
    ),
})
clinic = Sonic(
    project="dental-clinic",
    machine=front_desk.name,
    context="Use DentaSoft for patient records.",
    programs={"dentasoft": Program(
        description="Patient records, appointments and balances.",
        instructions="Open when patient information is needed; log in if prompted.",
    )},
)
# Declare operations with @clinic.operation as usual, then at startup:
await front_desk.sync()
await clinic.sync()
# At shutdown:
await front_desk.aclose()
await clinic.aclose()
```

These syncs store configuration in the compute-box; neither opens an app. During jobs
the AI can inspect running applications and choose when to open a project program by ID.
Paths are absolute paths on the named Windows machine. Use the same `url` / `api_key`
settings for both objects when overriding the environment defaults. For a Python test
app, configure the absolute Python executable and pass the absolute script path in `args`.

Machine sync replaces that machine's complete program registry; configure it once for all
projects sharing the machine. An empty registry requires `sync(allow_empty=True)`.
Project `programs=None` (the default) preserves existing configuration; `programs={}`
explicitly clears it. Program and operation syncs are separate HTTP requests. The existing
`context` behavior is unchanged: it is included in each operation's instructions.

## Operations

Turn the tasks of a legacy program into typed async functions.

```python
from typing import Annotated
from pydantic import BaseModel, Field
from sonic_screwdriver import Sonic

dentasoft = Sonic(project="dental-clinic", machine="dentist-front-desk")

class BalanceChange(BaseModel):
    previous_balance: float
    new_balance: float

@dentasoft.operation
async def update_balance(patient_id: str, balance: Annotated[float, Field(ge=0)]) -> BalanceChange:
    """Set a patient's Balance Due.

    Find the patient by Patient ID, click Edit, replace Balance Due, click Save,
    answer Yes, then re-read Balance Due to confirm it changed.
    """

await dentasoft.sync()                                  # once, at startup
change = await update_balance("P-1004", balance=0)      # typed result
```

- The **signature** is the input, the **return type** is the output, the **docstring** is
  the description (first paragraph) and the agent's instructions (the rest). The body is
  never run.
- `sync()` makes the project's operations on the compute-box match the ones defined in
  code, in one call. Safe to repeat.
- Calls validate arguments before sending and validate the result before returning.
  Failures raise `SonicError` with a stable `code`.
- Per-call options: `await update_balance.with_options(idempotency_key="inv-5521")(...)`.
- `SONIC_URL` and `SONIC_API_KEY` environment variables configure the connection. Without
  `SONIC_URL`, the SDK uses the hosted compute-box at `https://app.sonicscrew.click`; set it (for
  example `http://localhost:8080`) to use your own.

Install locally: `pip install -e sdk/python`.

`dentasoft.definitions()` returns the exact JSON that `sync()` sends, if you want to
write it to files instead.

## Batch retrieval and resumable migration

An operation returning `list[Record]` can retrieve a bounded batch or power a migration.
The operation's docstring is the application-specific navigation guide; the execution
mechanism does not assume a table, pagination, search box, or known record IDs.

```python
# One job; get up to 10 records and return. key names a stable source identity field.
batch = await transactions.batch(
    limit=10, key="id", instruction="Get the 10 most recent entries by posting date."
)

# Multiple bounded jobs; carry working notes and conversation across checkpoints.
migration = await transactions.migrate(
    batch_size=10, key="id", instruction="Extract every entry in the register."
)
print(migration.id)  # persist this so your application can resume
async for batch in migration:
    await destination.upsert_many(batch.records)
    await batch.ack()  # only after destination commit

# After reconnecting/restarting (declare the same operation for typed records):
migration = await ledger.resume(saved_session_id)
```

The scratchpad is a backend-persisted text string available to ordinary jobs too. A
migration carries it and conversation history between jobs. History over 8 MiB is
compacted at a job boundary to the current instructions, screenshot and scratchpad.
The latest complete model/tool exchange is retained too, so observations returned
just before an automatic yield remain available for interpretation.
Revisiting source data is prompt guidance, not a mandatory second pass.

`batch_size` is a maximum delivered record count, not a page number or checkpoint.
A job can return fewer records (even none after checking absent candidates) when it
needs to yield. `done` means the entire requested scope is exhausted; `reason` explains
the evidence. This is the agent's conclusion, not an independently certified result.
Use explicit bounds for candidate searches; consecutive misses do not prove exhaustion.
Between model calls the runner automatically yields saved output before time, turn
or action limits are reached. A model call or desktop action that itself times out
can still fail; already saved partial records remain inspectable on that failed job.
The runner rejects an early partial finish while scope remains and execution budget
is available. Output schemas must allow empty/partial batches (no positive minimum
length); the requested limit must respect any declared maximum length.

For already-understood read-only navigation, the agent can use `inspect_sequence` to
group actions without a model round trip for every click. It receives a screenshot
per labeled group (and explicit screenshot action); intermediate actions and screens
are still audited. This is optional and inappropriate for writes or unknown dialogs.

Migration jobs start only when the SDK requests the next batch. Unacknowledged output
is replayed, not re-executed. Delivery is **at least once**: upsert by stable identity
and/or store `(session_id, job_id)` destination receipts. `ack()` is idempotent. Requesting
another batch before ack raises `batch_unacknowledged`.

The caller owns destination storage. The backend retains pending records as job output,
alongside its usual job history; it does not create a separate destination database.
Failed jobs expose saved partial records and working notes through `GET /v1/jobs/{id}`.
The SDK delivers those saved records as a typed batch with `batch.partial=True`,
`batch.error` holding the original failure, and `batch.done=False`. This applies to
both `.batch()` and migration iteration. A failure with no saved records still raises.

Save partial records just like any other batch, then call `ack()`. For a failed job,
acknowledgment records delivery only: it does not advance the navigation checkpoint
or mark the session complete. Unacknowledged partial output replays on reconnect.
After acknowledgment, iteration raises the original error instead of silently
continuing; explicitly retry from the last successful checkpoint if appropriate:

```python
async for batch in migration:
    await destination.upsert_many(batch.records)
    await batch.ack()
    if batch.partial:
        # Log/inspect batch.error. Retry only when appropriate for this failure.
        await migration.retry()
```

Already-failed jobs, including ones created before this fix, can be recovered without
running the UI again:

```python
batch = await transactions.recover_batch(saved_job_id)
await destination.upsert_many(batch.records)
await batch.ack()  # session delivery receipt if the job belonged to a migration
```

Retry from the last acknowledged checkpoint may reread source records. These helpers
are intended for extraction; do not use retries to replay non-idempotent UI writes.
The default `max_batches=1000` bounds each iterator; reaching it raises `migration_limit`
and leaves the session resumable. Existing server timeout, step and spend caps apply.
Limits and identity keys are required; `limit`, `key`, `instruction`, `batch_size`, and
`max_batches` are reserved helper arguments. Operation parameters with those names can
still be used through ordinary calls; rename them to use these helpers.

See [the complete LedgerDesk example](examples/extraction.py) for destination commits,
receipt-based replay handling and resume.

## Modules

- `client.py` the `Sonic` project object: declaring, syncing, running jobs
- `operation.py` turns a typed, documented function into an operation
- `errors.py` the one exception type, `SonicError`
- `_sse.py` reads the job's event stream
