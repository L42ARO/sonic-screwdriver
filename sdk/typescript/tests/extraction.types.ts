import { z } from "zod";
import { Sonic, Batch, Migration } from "../src/index.js";

async function checkedTypes() {
  const sonic = new Sonic({ project: "test", machine: "desk" });
  const read = sonic.operation({ name: "read", description: "Read", instructions: "Read",
    input: z.object({ after: z.string().optional() }),
    output: z.array(z.object({ reference: z.string(), value: z.number() })) });
  const batch: Batch<{ reference: string; value: number }[]> = await read.batch({}, { limit: 5, key: "reference" });
  batch.records[0].value.toFixed(2);
  // @ts-expect-error records preserve the declared field types
  batch.records[0].value.toUpperCase();
  const migration: Migration<{ reference: string; value: number }[]> = await read.resume("ses");
  for await (const next of migration) next.records[0].reference.toUpperCase();
  const scalar = sonic.operation({ name: "scalar", description: "Read", instructions: "Read", input: z.object({}), output: z.object({ value: z.number() }) });
  // @ts-expect-error extraction helpers are exposed only for array-output operations
  scalar.batch({}, { limit: 5, key: "reference" });
  // @ts-expect-error operation input is still validated by the type checker
  read.batch({ after: 12 }, { limit: 5, key: "reference" });
}
void checkedTypes;
