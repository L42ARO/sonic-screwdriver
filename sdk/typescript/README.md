# sonic-screwdriver (TypeScript SDK)

```sh
npm install sonicscrew zod
```

Set `SONIC_URL` (default `https://app.sonicscrew.click`) and `SONIC_API_KEY` (from the
dashboard's API keys page).

> Prototype (0.x): the API may change between minor versions.

## Project programs and machine installations

```ts
import { Sonic, Machine } from "sonicscrew";

const frontDesk = new Machine({
  name: "dentist-front-desk",
  programs: {
    dentasoft: {
      executable: String.raw`C:\Program Files\DentaSoft\DentaSoft.exe`,
      working_directory: String.raw`C:\Program Files\DentaSoft`,
      window_title_contains: "DentaSoft",
      args: [],
      startup_timeout_ms: 30_000,
    },
  },
});
const clinic = new Sonic({
  project: "dental-clinic",
  machine: frontDesk.name,
  context: "Use DentaSoft for patient records.",
  programs: {
    dentasoft: {
      description: "Patient records, appointments and balances.",
      instructions: "Open when patient information is needed.",
    },
  },
});
// Declare operations as usual, then:
await frontDesk.sync();
await clinic.sync();
```

The compute-box stores both registries. Machine sync replaces all installations on that
machine; configure it once for all projects sharing it. An empty machine map requires
`sync({ allowEmpty: true })`. Omitting project `programs` preserves existing configuration;
`programs: {}` explicitly clears it. Project program and operation syncs are separate
requests. Both constructors accept `url` and `apiKey` with the usual environment defaults.
Installation field names use the wire format shown above. Paths refer to the named
Windows machine. During jobs the AI chooses which registered programs to open and when;
sync does not launch them.

## Operations

Turn the tasks of a legacy program into typed async functions, with Zod schemas.

```ts
import { z } from "zod";
import { Sonic } from "sonicscrew";

const dentasoft = new Sonic({ project: "dental-clinic", machine: "dentist-front-desk" });

export const updateBalance = dentasoft.operation({
  name: "update_balance",
  description: "Set a patient's Balance Due.",
  instructions: "Find the patient by Patient ID, click Edit, replace Balance Due, Save, answer Yes.",
  input: z.object({ patientId: z.string(), balance: z.number().min(0) }),
  output: z.object({ previousBalance: z.number(), newBalance: z.number() }),
});

await dentasoft.sync();                                                // once, at startup
const change = await updateBalance({ patientId: "P-1004", balance: 0 }); // typed result
```

- `sync()` makes the project's operations on the compute-box match the ones declared, in
  one call. It refuses to sync an empty project.
- Calls validate input before sending and output before returning, and throw
  `SonicError` with a stable `code` on failure.
- Per-call options go in a second argument: `{ idempotencyKey, machine, onStep }`.
- `SONIC_URL` and `SONIC_API_KEY` environment variables configure the connection. Without
  `SONIC_URL`, the SDK uses the hosted compute-box at `https://app.sonicscrew.click`; set it (for
  example `http://localhost:8080`) to use your own.
- Zod 4 is a peer dependency, so the SDK uses the app's own copy.

## Batch retrieval and migrations

An array-output operation shares one navigation guide and schema across both modes:

```ts
const transactions = ledger.operation({
  name: "transactions", description: "Read entries",
  instructions: "Open LedgerDesk. Scroll the register; double-click a row for full details. Use the entry reference as id. Do not edit records.",
  input: z.object({}),
  output: z.array(z.object({ id: z.string(), date: z.string(), vendor: z.string(), total: z.string() })),
});
await ledger.sync();

const batch = await transactions.batch({}, {
  limit: 10, key: "id", instruction: "Get the first 10 entries",
});

const migration = await transactions.migrate({}, {
  batchSize: 10, key: "id", instruction: "Extract every entry",
  maxBatches: 1000,
});
console.log(migration.id); // persist for reconnect/restart
for await (const batch of migration) {
  await destination.upsertMany(batch.records);
  await batch.ack(); // only after destination commit
  if (batch.partial) throw batch.error; // records survive; original failure stays visible
}

// Declare the same operation for schema validation and inferred record types:
const resumed = await transactions.resume(savedSessionId);
const recovered = await transactions.recoverBatch(savedJobId); // no UI rerun
```

`limit`/`batchSize` are record bounds, not page numbers. Jobs can yield fewer records
near execution limits; an empty batch can represent progress through absent IDs.
`done` means the whole requested scope is exhausted, not merely that one batch ended.
Revisiting is prompt guidance, not a mandatory second pass. Source discovery and
navigation come from the developer's guide, not a built-in application adapter.

The backend persists a scratchpad and bounded conversation history across migration
jobs. The caller owns destination storage. Delivery is **at least once**: upsert by
source identity and/or store `(sessionId, jobId)` receipts. Unacknowledged batches replay;
`ack()` is idempotent. Failed jobs with saved records yield `partial=true`, `error`
and `done=false`. Partial acknowledgment records delivery without committing failed
navigation state. Subsequent iteration raises the original error; call
`migration.retry()` explicitly to retry from the last successful checkpoint. Failures
without records raise immediately. Retry can reread records, so destination writes
must tolerate repeats.

`ledger.resume(id)` also works; it returns `Migration<unknown[]>` and uses the locally
declared schema when available. Prefer `transactions.resume(id)` for inferred types and
operation-scope checking. `maxBatches` limits each iterator (default 1000); reaching it
leaves the session resumable. `machine` and `onStep` are supported in extraction options;
`idempotencyKey` applies to standalone batch calls. These helpers are for reads, not
replaying non-idempotent UI writes. Server job time, step and spend limits still apply.

See [the typed storage-callback example](examples/extraction.ts).

Build: `npm install && npm run build`. Test: `npm test` (HTTP/SSE behavior plus type checks).
Apps in this repo install it with
`"sonic-screwdriver": "file:../../sdk/typescript"` and `install-links=true` in `.npmrc`.
