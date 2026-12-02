# sonic-screwdriver (Go SDK)

```sh
go get github.com/L42ARO/sonic-screwdriver/sdk/go@latest
```

Set `SONIC_URL` (default `https://app.sonicscrew.click`) and `SONIC_API_KEY` (from the
dashboard's API keys page).

> Prototype (0.x): the API may change between minor versions.

## Project programs and machine installations

```go
frontDesk := sonic.NewMachine("dentist-front-desk", map[string]sonic.InstalledProgram{
    "dentasoft": {
        Executable: `C:\Program Files\DentaSoft\DentaSoft.exe`,
        WorkingDirectory: `C:\Program Files\DentaSoft`,
        WindowTitleContains: "DentaSoft",
        StartupTimeoutMS: 30000,
    },
})
clinic := sonic.NewProject("dental-clinic",
    sonic.WithMachine(frontDesk.Name),
    sonic.WithContext("Use DentaSoft for patient records."),
    sonic.WithPrograms(map[string]sonic.Program{
        "dentasoft": {Description: "Patient records, appointments and balances."},
    }),
)
// Define operations as usual, then sync at startup (handle errors in your application):
if err := frontDesk.Sync(ctx); err != nil { return err }
if err := clinic.Sync(ctx); err != nil { return err }
```

Both constructors accept `WithURL` and `WithAPIKey`. Machine sync replaces its complete
installation registry, independently of project operations; `frontDesk.Sync(ctx, true)`
explicitly permits clearing an empty registry. A nil project `Programs` map preserves
existing configuration; a non-nil empty map clears it. Project program and operation syncs
are separate requests. Paths refer to the named Windows machine. Sync only stores
configuration; the AI chooses which project programs to inspect or open during each job.

## Operations

Turn the tasks of a legacy program into typed Go operations. Input and output are plain
structs; their JSON and `jsonschema` tags become the schemas.

```go
var DentalClinic = sonic.NewProject("dental-clinic", sonic.WithMachine("dentist-front-desk"))

var UpdateBalance = sonic.Define[UpdateBalanceInput, BalanceChange](DentalClinic, sonic.Spec{
	Name:         "update_balance",
	Description:  "Set a patient's Balance Due.",
	Instructions: "Find the patient by Patient ID, click Edit, replace Balance Due, Save, answer Yes.",
})

err := DentalClinic.Sync(ctx)                                      // once, at startup
change, err := UpdateBalance.Run(ctx, UpdateBalanceInput{PatientID: "P-1004"})
```

- `Sync` makes the project's operations on the compute-box match the ones declared, in
  one call. It refuses to sync an empty project.
- `Run` returns `(O, error)`. Errors are `*sonic.Error` with a stable `Code`;
  `sonic.Code(err)` reads it.
- Per-call options: `sonic.IdempotencyKey`, `sonic.OnMachine`, `sonic.OnStep`.
- The input is checked by the compute-box against the schema; Go's type system covers the
  rest on the caller's side.
- `SONIC_URL` and `SONIC_API_KEY` environment variables configure the connection. Without
  `SONIC_URL`, the SDK uses the hosted compute-box at `https://app.sonicscrew.click`; set it (for
  example `http://localhost:8080`) to use your own.

Install with `go get github.com/L42ARO/sonic-screwdriver/sdk/go` and import it as
`sonic "github.com/L42ARO/sonic-screwdriver/sdk/go"`. Apps in this repo use the local copy
through a `replace` directive in their `go.mod`.

## Batch retrieval and migrations

Declare a slice-output operation using the same `Define` API. For example,
`transactions := sonic.Define[struct{}, []Transaction](ledger, spec)`, where
`Transaction` has JSON-tagged source fields and `spec.Instructions` is the navigation
guide. Sync it with `ledger.Sync(ctx)`.

```go
batch, err := transactions.Batch(ctx, struct{}{}, sonic.BatchOptions{
    Limit: 10, Key: "id", Instruction: "Get the first 10 entries",
})
if err != nil { return err }
// batch.Records is []Transaction; batch.Partial() and batch.Error expose saved failures.

migration, err := transactions.Migrate(ctx, struct{}{}, sonic.MigrationOptions{
    BatchSize: 10, Key: "id", Instruction: "Extract every entry", MaxBatches: 1000,
})
if err != nil { return err }
fmt.Println(migration.ID) // persist for restart/reconnect
for batch, err := range migration.Batches(ctx) {
    if err != nil { return err }
    if err = destination.UpsertMany(batch.Records); err != nil { return err }
    if err = batch.Ack(ctx); err != nil { return err }
    if batch.Partial() { return batch.Error } // records committed; original failure remains
}

// Resume with the declared output type, or recover an old job without UI execution:
resumed, err := transactions.Resume(ctx, savedSessionID, sonic.ResumeOptions{})
recovered, err := transactions.RecoverBatch(ctx, savedJobID)
```

`Next(ctx)` is also available and returns `io.EOF` at completion. Use one goroutine
per iterator. `Project.Resume` returns a migration of `[]map[string]any`; prefer the
operation's `Resume` for the declared slice type and operation-scope validation.

The record bound is not a page number. A job may yield fewer records (including zero
while checking missing candidates) near execution limits. `Done` means the requested
scope is exhausted; `Reason` explains why it stopped. The backend carries the scratchpad
and bounded conversation history across jobs. Revisit decisions remain prompt guidance.

The caller owns destination storage. Delivery is **at least once**; upsert by source
identity or persist `(sessionID, jobID)` receipts. Unacknowledged output replays, and
`Ack` is idempotent. Failed jobs with saved records return a batch with `Partial()==true`,
`Error` set, and `Done==false`; the method's error is nil so records reach the normal
storage path. Failures with no records return an error directly. A partial receipt does
not advance the failed navigation checkpoint. After ack, `Next` returns the original
failure unless `migration.Retry()` explicitly requests another attempt. Retry can
reread source records; destination writes must tolerate repeats.

`MaxBatches` bounds each iterator (zero defaults to 1000, negative is invalid); reaching
it leaves the session resumable. `OnMachine` and `OnStep` work with extraction calls;
`IdempotencyKey` is for standalone jobs, not session creation. Contexts bound HTTP
requests and streams; the backend can finish a running job after a client disconnects.
The server validates schemas; the SDK checks the batch envelope and decodes records
into the declared Go slice. Server time, step and spend limits still apply. These are
extraction helpers, not automatic retries for UI writes.

See [the storage-callback example](examples/extraction/extraction.go). Run checks with
`go test -race ./...`.
