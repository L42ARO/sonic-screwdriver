# SDKs

All three clients support ordinary typed operations, bounded batch retrieval and
resumable read-only migrations. The backend executes the same operation guide and
schema regardless of client language; destination storage belongs to the caller.

| Capability | [Python](python/) | [TypeScript](typescript/) | [Go](go/) |
|---|---|---|---|
| One bounded batch | `op.batch(...)` | `op.batch(input, options)` | `op.Batch(ctx, input, options)` |
| Start migration | `op.migrate(...)` | `op.migrate(input, options)` | `op.Migrate(ctx, input, options)` |
| Resume | `project.resume(id)` | `op.resume(id)` / `project.resume(id)` | `op.Resume(ctx, id, options)` / `project.Resume(...)` |
| Recover saved job output | `op.recover_batch(id)` | `op.recoverBatch(id)` | `op.RecoverBatch(ctx, id)` |
| Save before acknowledging | `batch.ack()` | `batch.ack()` | `batch.Ack(ctx)` |
| Partial output + original error | `batch.partial`, `batch.error` | `batch.partial`, `batch.error` | `batch.Partial()`, `batch.Error` |
| Explicit retry | `await migration.retry()` | `migration.retry()` | `migration.Retry()` |

Batch helpers require array/slice outputs, a stable source identity key and a limit
of 1..500 records. Instructions are limited to 16,000 UTF-8 bytes. A job can yield a
smaller batch near execution limits; `done` means the whole caller scope is exhausted.
The migration iterator requests each next job only after acknowledgment, carrying
the backend scratchpad and bounded conversation history. Revisit decisions remain
prompt guidance, not a mandatory second pass.

Delivery is **at least once**. Commit idempotent destination writes before acking.
Unacknowledged output replays on reconnect. A failed job's saved records are delivered
as partial output; its delivery receipt does not advance failed navigation state.
After partial ack, the original failure is raised/returned unless the caller explicitly
retries. A retry can reread source records, so upsert by source identity or use receipts.

See each SDK's README and examples for language-specific types, error handling and
iteration. The [performance charts](../README.md#extraction-performance) measure the
model/UI workflow using the Python client, not relative SDK execution speed.

## Checks

- TypeScript: `npm test` from `typescript/` (HTTP/SSE cases, build and type checks).
- Go: `go test -race ./...` from `go/` (HTTP/SSE cases, examples and race detection).
- Python: `python -m unittest discover -s tests -v` from `python/`.
- Both new clients against the actual backend: build TypeScript, set
  `SONIC_SDK_CONTRACTS=1`, then run `go test ./internal/routes -run TestSDKExtractionContracts -v`
  from `compute-box/`. These contract checks use no model or desktop input.
