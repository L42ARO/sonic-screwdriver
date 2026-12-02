// Invoked by the compute-box's opt-in TestSDKExtractionContracts. Real backend,
// schema validation, SQLite, authentication and SSE; no model or desktop input.
import assert from "node:assert/strict";
import { z } from "zod";
import { Sonic } from "../dist/index.js";
const sonic = new Sonic({ project: "typescript-contract", machine: process.env.SONIC_MACHINE });
const read = sonic.operation({ name: "read", description: "Read", instructions: "Protocol fixture",
  input: z.object({ mode: z.string() }), output: z.array(z.object({ reference: z.string(), value: z.number() })) });
await sonic.sync();
const normal = await read.batch({ mode: "normal" }, { limit: 2, key: "reference" });
assert.equal(normal.records[0].value, 3);
const failed = await read.batch({ mode: "partial" }, { limit: 2, key: "reference" });
assert.equal(failed.partial, true);
assert.deepEqual((await read.recoverBatch(failed.jobId)).records, failed.records);
const migration = await read.migrate({ mode: "normal" }, { batchSize: 2, key: "reference" });
const first = (await migration.next()).value;
await assert.rejects(migration.next(), e => e.code === "batch_unacknowledged");
const resumed = await read.resume(migration.id);
const replay = (await resumed.next()).value;
assert.equal(replay.jobId, first.jobId);
await replay.ack();
const second = (await resumed.next()).value;
assert.equal(second.done, true);
await second.ack();
assert.equal((await resumed.next()).done, true);
const partialMigration = await read.migrate({ mode: "partial" }, { batchSize: 2, key: "reference" });
const partial = (await partialMigration.next()).value;
assert.equal(partial.partial, true);
await partial.ack();
const partialResume = await read.resume(partialMigration.id);
await assert.rejects(partialResume.next(), e => e.code === "agent_gave_up");
partialResume.retry();
const retried = (await partialResume.next()).value;
assert.equal(retried.partial, false);
assert.equal(retried.done, true);
await retried.ack();
console.log("TypeScript backend extraction contract passed");
