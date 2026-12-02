import { z } from "zod";
import { Sonic } from "sonicscrew";

const ledger = new Sonic({ project: "ledgerdesk-migration", machine: process.env.SONIC_MACHINE ?? "demo-machine",
  programs: { ledgerdesk: { description: "LedgerDesk accounting register" } } });
const transactions = ledger.operation({ name: "transactions", description: "Read accounting entries",
  instructions: "Open ledgerdesk if needed. Scroll the register vertically and horizontally. Double-click a row for full Entry details; Escape returns to the register. Use the entry reference as id. Read dates as ISO and amounts as decimal strings. Extract only the fields requested by the output schema. The footer shows the row interval and total. Do not edit records.",
  input: z.object({}), output: z.array(z.object({ id: z.string(), date: z.string(), vendor: z.string(), total: z.string() })) });
export type Transaction = Awaited<ReturnType<typeof transactions>>[number];

export async function getBatch() {
  await ledger.sync();
  return transactions.batch({}, { limit: 10, key: "id", instruction: "Get the first 10 entries in the register" });
}

/** Configure the machine installation first. save must commit durable, idempotent
 * destination writes before resolving. Persist the returned/logged session ID. */
export async function migrate(save: (records: Transaction[]) => Promise<void>, sessionId?: string) {
  if (!sessionId) await ledger.sync();
  const migration = sessionId ? await transactions.resume(sessionId)
    : await transactions.migrate({}, { batchSize: 10, key: "id", instruction: "Extract every entry and reconcile with the displayed total" });
  console.log(`Session: ${migration.id}`);
  for await (const batch of migration) {
    await save(batch.records);
    await batch.ack();
    if (batch.partial) throw batch.error; // data committed; failure remains explicit
  }
}
