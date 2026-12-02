import { SonicError } from "./errors.js";
import type { Step } from "./client.js";

export interface BatchOptions {
  limit: number;
  key: string;
  instruction?: string;
}

export interface MigrationOptions {
  batchSize: number;
  key: string;
  instruction?: string;
  maxBatches?: number;
  machine?: string;
  onStep?: (step: Step) => void;
}

export interface Session {
  id: string;
  project: string;
  operation: string;
  status: string;
}

export interface ExtractionTransport {
  json<T>(method: string, path: string, body?: unknown): Promise<T>;
  follow(jobId: string, onStep?: (step: Step) => void): Promise<unknown>;
}

export function batchOptions(limit: number, key: string, instruction = "") {
  if (!Number.isInteger(limit) || limit < 1 || limit > 500 || typeof key !== "string" || !key.trim()
      || typeof instruction !== "string" || new TextEncoder().encode(instruction).length > 16000) {
    throw new SonicError("invalid_input", "limit must be 1..500, key nonblank, and instruction at most 16000 UTF-8 bytes");
  }
  return { limit, key, instruction };
}

export function checkMaxBatches(value = 1000) {
  if (!Number.isInteger(value) || value < 1) throw new SonicError("invalid_input", "maxBatches must be a positive integer");
  return value;
}

export function envelope(value: unknown, jobId: string) {
  const data = value as { records?: unknown; done?: unknown; reason?: unknown } | null;
  if (!data || !Array.isArray(data.records) || typeof data.done !== "boolean" || typeof data.reason !== "string") {
    throw new SonicError("output_invalid", "invalid extraction batch envelope", jobId);
  }
  return { records: data.records, done: data.done, reason: data.reason };
}

/** Records belong to the caller. A partial batch preserves the original job error. */
export class Batch<R extends unknown[]> {
  acknowledged = false;
  constructor(
    readonly records: R,
    readonly jobId: string,
    readonly done: boolean,
    readonly reason: string,
    readonly error?: SonicError,
    private readonly acknowledge?: () => Promise<void>,
  ) {}
  get partial() { return this.error !== undefined; }
  async ack(): Promise<void> {
    if (!this.acknowledged) {
      await this.acknowledge?.();
      this.acknowledged = true;
    }
  }
}

/** At-least-once delivery; acknowledge only after committing destination storage. */
export class Migration<R extends unknown[]> implements AsyncIterableIterator<Batch<R>> {
  readonly id: string;
  private previous?: Batch<R>;
  private delivered = 0;
  private retryRequested = false;
  private closed = false;
  private busy = false;
  private readonly maxBatches: number;
  constructor(
    private readonly transport: ExtractionTransport,
    session: Session,
    private readonly parse: (records: unknown, jobId: string) => R,
    private readonly options: { maxBatches?: number; onStep?: (step: Step) => void } = {},
  ) {
    this.id = session.id;
    this.maxBatches = checkMaxBatches(options.maxBatches);
  }
  [Symbol.asyncIterator]() { return this; }
  /** Explicit retry from the last successful checkpoint; source records may repeat. */
  retry() { this.retryRequested = true; }
  async return(): Promise<IteratorResult<Batch<R>>> {
    this.closed = true;
    return { done: true, value: undefined };
  }
  async next(): Promise<IteratorResult<Batch<R>>> {
    if (this.busy) throw new SonicError("concurrent_iteration", "iterate one migration sequentially");
    this.busy = true;
    try { return await this.advance(); } finally { this.busy = false; }
  }
  private async advance(): Promise<IteratorResult<Batch<R>>> {
    if (this.closed) return { done: true, value: undefined };
    if (this.previous) {
      if (!this.previous.acknowledged) throw new SonicError("batch_unacknowledged", "save and acknowledge the previous batch");
      if (this.previous.done) return { done: true, value: undefined };
      if (this.previous.error && !this.retryRequested) throw this.previous.error;
    }
    const session = await this.transport.json<Session>("GET", `/v1/sessions/${this.id}`);
    if (session.status === "completed") return { done: true, value: undefined };
    if (this.delivered >= this.maxBatches) throw new SonicError("migration_limit", `reached ${this.maxBatches} batches; session ${this.id} remains resumable`);
    const next = await this.transport.json<{ job_id: string; partial_acknowledged?: boolean }>(
      "POST", `/v1/sessions/${this.id}/next`, { retry: this.retryRequested });
    this.retryRequested = false;
    let output: ReturnType<typeof envelope>;
    let failure: SonicError | undefined;
    try { output = envelope(await this.transport.follow(next.job_id, this.options.onStep), next.job_id); }
    catch (error) {
      if (!(error instanceof SonicError) || !error.partialRecords.length || next.partial_acknowledged) throw error;
      failure = error;
      output = { records: error.partialRecords, done: false, reason: error.message };
    }
    const batch = new Batch(this.parse(output.records, next.job_id), next.job_id, output.done, output.reason, failure,
      async () => {
        await this.transport.json("POST", `/v1/sessions/${this.id}/ack`,
          { job_id: next.job_id, ...(failure ? { partial: true } : {}) });
      });
    this.previous = batch;
    this.delivered++;
    return { done: false, value: batch };
  }
}

export async function recoverBatch<R extends unknown[]>(transport: ExtractionTransport, project: string,
  operation: string, jobId: string, parse: (records: unknown, jobId: string) => R): Promise<Batch<R>> {
  const data = await transport.json<{
    job: { project: string; operation: string; batch?: unknown; status: string; output?: unknown; session_id?: string };
    error?: { code: string; message: string }; partial_records?: unknown[];
  }>("GET", `/v1/jobs/${jobId}`);
  const job = data.job;
  if (job.project !== project || job.operation !== operation || !job.batch) throw new SonicError("invalid_input", "job does not belong to this batch operation", jobId);
  if (!["succeeded", "failed", "cancelled"].includes(job.status)) throw new SonicError("job_not_ready", "job is still running", jobId);
  let failure: SonicError | undefined;
  let output: ReturnType<typeof envelope>;
  if (job.status === "succeeded") output = envelope(job.output, jobId);
  else {
    failure = new SonicError(data.error?.code ?? job.status, data.error?.message ?? "job did not finish", jobId, data.partial_records);
    if (!failure.partialRecords.length) throw failure;
    output = { records: failure.partialRecords, done: false, reason: failure.message };
  }
  return new Batch(parse(output.records, jobId), jobId, output.done, output.reason, failure,
    job.session_id ? async () => {
      await transport.json("POST", `/v1/sessions/${job.session_id}/ack`, { job_id: jobId, ...(failure ? { partial: true } : {}) });
    } : undefined);
}
