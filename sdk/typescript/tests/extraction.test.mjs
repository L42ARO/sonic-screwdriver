import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { z } from "zod";
import { Sonic, SonicError } from "../dist/index.js";

async function fixture(t) {
  const state = { failed: false, partialAck: false, completed: false, done: true,
    jobId: "job_1", records: [{ reference: "r1", value: 3 }], calls: [], project: "test" };
  const server = createServer(async (request, response) => {
    let text = "";
    for await (const chunk of request) text += chunk;
    const body = text ? JSON.parse(text) : undefined;
    const path = request.url;
    state.calls.push({ method: request.method, path, body });
    assert.equal(request.headers.authorization, "Bearer test-key");
    const json = (value, status = 200) => { response.writeHead(status, { "content-type": "application/json" }); response.end(JSON.stringify(value)); };
    const session = { id: "ses_1", project: state.project, operation: "read", status: state.completed ? "completed" : "active" };
    if (path.endsWith("/sessions") || path === "/v1/sessions/ses_1") return json(session);
    if (path.endsWith("/next")) {
      if (body.retry) { state.failed = false; state.partialAck = false; state.jobId = "job_2"; }
      return json({ job_id: state.jobId, partial_acknowledged: state.partialAck }, 202);
    }
    if (path.endsWith("/ack")) {
      if (body.partial) state.partialAck = true; else state.completed = state.done;
      return json({ acknowledged: true });
    }
    const output = request.method === "POST" && !body?.batch ? state.records
      : { records: state.records, done: state.done, reason: "observed end" };
    if (request.method === "GET" && path === `/v1/jobs/${state.jobId}`) return json({
      job: { project: state.project, operation: "read", batch: { limit: 5 }, session_id: "ses_1",
        status: state.failed ? "failed" : "succeeded", output },
      error: { code: "agent_gave_up", message: "stopped after saving" }, partial_records: state.records,
    });
    response.writeHead(200, { "content-type": "text/event-stream" });
    response.write('event: step\ndata: {"n":1,"description":"read a record"}\n\n');
    response.end(state.failed
      ? `event: failed\ndata: ${JSON.stringify({ job_id: state.jobId, partial_records: state.records, error: { code: "agent_gave_up", message: "stopped after saving" } })}\n\n`
      : `event: succeeded\ndata: ${JSON.stringify({ job_id: state.jobId, output })}\n\n`);
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
  const sonic = new Sonic({ project: "test", machine: "desk", apiKey: "test-key", url: `http://127.0.0.1:${server.address().port}` });
  const read = sonic.operation({ name: "read", description: "Read", instructions: "Read the register",
    input: z.object({}), output: z.array(z.object({ reference: z.string(), value: z.number() })) });
  return { state, sonic, read };
}

test("bounded batch is one job; typed records and step callbacks survive", async t => {
  const { state, read } = await fixture(t);
  const steps = [];
  const batch = await read.batch({}, { limit: 5, key: "reference", instruction: "recent", onStep: step => steps.push(step) });
  assert.deepEqual(batch.records, state.records);
  assert.equal(batch.partial, false);
  assert.equal(steps.length, 1);
  assert.deepEqual(state.calls[0].body.batch, { limit: 5, key: "reference", instruction: "recent" });
  assert.equal(state.calls.some(call => call.path.includes("sessions")), false);
});

test("ordinary typed operation calls retain their original output shape", async t => {
  const { state, read } = await fixture(t);
  assert.deepEqual(await read({}), state.records);
  assert.equal(state.calls[0].body.batch, undefined);
  assert.equal(state.calls.length, 1);
});

test("migration requires ack and typed resume replays the pending job", async t => {
  const { state, sonic, read } = await fixture(t);
  const migration = await read.migrate({}, { batchSize: 5, key: "reference" });
  const first = (await migration.next()).value;
  await assert.rejects(migration.next(), e => e.code === "batch_unacknowledged");
  const resumed = await read.resume(migration.id);
  const replay = (await resumed.next()).value;
  assert.deepEqual(replay.records, first.records);
  assert.equal(replay.jobId, first.jobId);
  await replay.ack(); await replay.ack();
  assert.equal(state.calls.filter(call => call.path.endsWith("/ack")).length, 1);
  assert.equal((await resumed.next()).done, true);
  assert.equal((await (await sonic.resume(migration.id)).next()).done, true);
});

test("failed partial output is delivered, replayed, acknowledged separately, then explicitly retried", async t => {
  const { state, read } = await fixture(t);
  state.failed = true;
  const migration = await read.migrate({}, { batchSize: 5, key: "reference" });
  const partial = (await migration.next()).value;
  assert.equal(partial.partial, true);
  assert.equal(partial.done, false);
  assert.equal(partial.error.code, "agent_gave_up");
  const resumed = await read.resume(migration.id);
  const replay = (await resumed.next()).value;
  assert.deepEqual(replay.records, partial.records);
  await replay.ack();
  assert.equal(state.completed, false);
  assert.equal(state.partialAck, true);
  await assert.rejects(resumed.next(), e => e.code === "agent_gave_up");
  const again = await read.resume(migration.id);
  await assert.rejects(again.next(), e => e.code === "agent_gave_up");
  again.retry();
  const retried = (await again.next()).value;
  assert.equal(retried.jobId, "job_2");
  assert.equal(retried.partial, false);
  await retried.ack();
  assert.equal(state.completed, true);
});

test("standalone failed batch and old-job recovery retain saved data without new work", async t => {
  const { state, read } = await fixture(t);
  state.failed = true;
  const batch = await read.batch({}, { limit: 5, key: "reference" });
  assert.equal(batch.partial, true);
  state.calls.length = 0;
  const recovered = await read.recoverBatch(batch.jobId);
  assert.deepEqual(recovered.records, batch.records);
  assert.equal(state.calls.length, 1);
  assert.equal(state.calls[0].method, "GET");
  await recovered.ack();
  assert.equal(state.partialAck, true);
});

test("validation, empty failures, scope checks and limits do not silently deliver bad data", async t => {
  const { state, sonic, read } = await fixture(t);
  for (const limit of [0, 501, 1.5]) await assert.rejects(read.batch({}, { limit, key: "reference" }), e => e.code === "invalid_input");
  await assert.rejects(read.batch({}, { limit: 5, key: "reference", instruction: "é".repeat(8001) }), e => e.code === "invalid_input");
  await assert.rejects(read.migrate({}, { batchSize: 5, key: "reference", maxBatches: 0 }), e => e.code === "invalid_input");
  assert.equal(state.calls.length, 0);
  state.failed = true; state.records = [];
  await assert.rejects(read.batch({}, { limit: 5, key: "reference" }), e => e instanceof SonicError && e.code === "agent_gave_up");
  state.records = [{ reference: "r1", value: "bad" }];
  await assert.rejects(read.batch({}, { limit: 5, key: "reference" }), e => e.code === "output_invalid");
  state.project = "another";
  await assert.rejects(sonic.resume("ses_1"), e => e.code === "invalid_input");
  await assert.rejects(read.recoverBatch("job_1"), e => e.code === "invalid_input");
});

test("a migration limit leaves its session resumable and does not queue extra work", async t => {
  const { state, read } = await fixture(t);
  state.done = false;
  const migration = await read.migrate({}, { batchSize: 5, key: "reference", maxBatches: 1 });
  await (await migration.next()).value.ack();
  await assert.rejects(migration.next(), e => e.code === "migration_limit");
  assert.equal(state.calls.filter(call => call.path.endsWith("/next")).length, 1);
});
