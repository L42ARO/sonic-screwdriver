/**
 * A project on the compute-box and the operations it exposes.
 *
 * Everything underneath is plain HTTP + JSON:
 *
 *   PUT  /v1/projects/{project}/operations                sync every operation, one call
 *   POST /v1/projects/{project}/operations/{name}/jobs    run one, progress streamed as SSE
 *   GET  /v1/machines                                     which local-agents are online
 */
import { z } from "zod";
import { SonicError } from "./errors.js";
import { events } from "./sse.js";
import { Batch, Migration, batchOptions, checkMaxBatches, envelope, recoverBatch } from "./extraction.js";
import type { BatchOptions, MigrationOptions, Session, ExtractionTransport } from "./extraction.js";

/** The hosted compute-box, used when neither `url` nor SONIC_URL is set. */
export const DEFAULT_URL = "https://app.sonicscrew.click";

export interface Program {
  description: string;
  instructions?: string;
}

export interface InstalledProgram {
  executable: string;
  args?: string[];
  working_directory?: string;
  window_title_contains: string;
  startup_timeout_ms?: number;
}

export interface MachineOptions {
  name: string;
  programs: Record<string, InstalledProgram>;
  url?: string;
  apiKey?: string;
}

export interface SonicOptions {
  /** Project name on the compute-box. Operation names only need to be unique within it. */
  project: string;
  /** Local-agent that jobs run on by default. */
  machine?: string;
  /** Added to every operation's instructions, for things they all need (e.g. how to log in). */
  context?: string;
  /** Omit to preserve existing configuration; {} explicitly clears it. */
  programs?: Record<string, Program>;
  /** Defaults to the SONIC_URL environment variable, then DEFAULT_URL (the hosted compute-box). */
  url?: string;
  /** Defaults to the SONIC_API_KEY environment variable. */
  apiKey?: string;
}

export interface OperationSpec<I extends z.ZodObject, O extends z.ZodType> {
  name: string;
  description: string;
  /** Plain-language instructions for the agent. Nobody scripts the clicks. */
  instructions: string;
  input: I;
  output: O;
}

export interface Step {
  n: number;
  description: string;
}

export interface RunOptions {
  machine?: string;
  /** Retrying with the same key returns the original job instead of running it again. */
  idempotencyKey?: string;
  onStep?: (step: Step) => void;
}

export interface Definition {
  name: string;
  description: string;
  instructions: string;
  input: unknown;
  output: unknown;
}

/** An operation is an async function: typed input in, typed output out. */
export type Operation<I extends z.ZodObject, O extends z.ZodType> = ((
  input: z.input<I>,
  options?: RunOptions,
) => Promise<z.output<O>>) & { readonly definition: Definition } & (z.output<O> extends unknown[] ? {
  batch(input: z.input<I>, options: BatchOptions & RunOptions): Promise<Batch<z.output<O>>>;
  migrate(input: z.input<I>, options: MigrationOptions): Promise<Migration<z.output<O>>>;
  recoverBatch(jobId: string): Promise<Batch<z.output<O>>>;
  resume(sessionId: string, options?: { maxBatches?: number; onStep?: (step: Step) => void }): Promise<Migration<z.output<O>>>;
} : {});

export class Sonic {
  readonly project: string;
  readonly machine?: string;
  readonly context: string;
  readonly programs?: Record<string, Program>;
  readonly url: string;
  private readonly apiKey?: string;
  private readonly operations = new Map<string, Definition>();
  private readonly outputs = new Map<string, z.ZodType>();

  constructor(options: SonicOptions) {
    this.project = options.project;
    this.machine = options.machine;
    this.context = (options.context ?? "").trim();
    this.programs = options.programs;
    this.url = (options.url ?? (process.env.SONIC_URL || DEFAULT_URL)).replace(/\/$/, "");
    this.apiKey = options.apiKey ?? process.env.SONIC_API_KEY;
  }

  /** Declare an operation. Returns an async function you call like any other. */
  operation<I extends z.ZodObject, O extends z.ZodType>(spec: OperationSpec<I, O>): Operation<I, O> {
    if (this.operations.has(spec.name)) {
      throw new Error(`operation ${spec.name} is declared twice in ${this.project}`);
    }
    const definition: Definition = {
      name: spec.name,
      description: spec.description,
      instructions: [this.context, spec.instructions.trim()].filter(Boolean).join("\n\n"),
      input: z.toJSONSchema(spec.input),
      output: z.toJSONSchema(spec.output),
    };
    this.operations.set(spec.name, definition);
    this.outputs.set(spec.name, spec.output);

    const run = async (input: z.input<I>, options: RunOptions = {}): Promise<z.output<O>> => {
      const parsed = spec.input.safeParse(input);
      if (!parsed.success) throw new SonicError("invalid_input", `${spec.name}: ${parsed.error.message}`);
      const { output, jobId } = await this.runJob(spec.name, parsed.data, options);
      const result = spec.output.safeParse(output);
      if (!result.success) throw new SonicError("output_invalid", `${spec.name}: ${result.error.message}`, jobId);
      return result.data;
    };
    const parseInput = (input: unknown) => {
      const value = spec.input.safeParse(input);
      if (!value.success) throw new SonicError("invalid_input", value.error.message);
      return value.data;
    };
    const parseRecords = (records: unknown, jobId: string): unknown[] => {
      const result = spec.output.safeParse(records);
      if (!result.success || !Array.isArray(result.data)) throw new SonicError("output_invalid", result.success ? "expected records array" : result.error.message, jobId);
      return result.data;
    };
    const requireArray = () => {
      if ((definition.output as { type?: string }).type !== "array") throw new SonicError("invalid_input", "batch operations must return an array of records");
    };
    const transport = this.extractionTransport();
    return Object.assign(run, { definition,
      batch: async (input: unknown, options: BatchOptions & RunOptions) => {
        requireArray();
        const batch = batchOptions(options.limit, options.key, options.instruction);
        let result;
        try { result = await this.runJob(spec.name, parseInput(input), options, batch); }
        catch (error) {
          if (!(error instanceof SonicError) || !error.partialRecords.length) throw error;
          return new Batch(parseRecords(error.partialRecords, error.jobId!), error.jobId!, false, error.message, error);
        }
        const output = envelope(result.output, result.jobId!);
        return new Batch(parseRecords(output.records, result.jobId!), result.jobId!, output.done, output.reason);
      },
      migrate: async (input: unknown, options: MigrationOptions) => {
        requireArray(); checkMaxBatches(options.maxBatches);
        const batch = batchOptions(options.batchSize, options.key, options.instruction);
        const machine = options.machine ?? this.machine;
        if (!machine) throw new SonicError("invalid_input", "machine is required");
        const data = await transport.json<Session>("POST", `/v1/projects/${this.project}/operations/${spec.name}/sessions`,
          { machine, input: parseInput(input), batch });
        return new Migration(transport, data, parseRecords, options);
      },
      recoverBatch: (jobId: string) => recoverBatch(transport, this.project, spec.name, jobId, parseRecords),
      resume: async (sessionId: string, options = {}) => {
        requireArray();
        const data = await transport.json<Session>("GET", `/v1/sessions/${sessionId}`);
        if (data.project !== this.project || data.operation !== spec.name) throw new SonicError("invalid_input", "session belongs to another operation");
        return new Migration(transport, data, parseRecords, options);
      },
    }) as unknown as Operation<I, O>;
  }

  definitions(): Definition[] {
    return [...this.operations.values()];
  }

  /**
   * Make the project's operations on the compute-box match the ones declared here.
   * Syncing nothing would delete every operation in the project, so it is refused
   * unless `allowEmpty` is set; it usually means the declaring module was never imported.
   */
  async sync({ allowEmpty = false } = {}): Promise<Record<string, string[]>> {
    if (!this.operations.size && !allowEmpty) {
      throw new SonicError("invalid_input", `no operations declared in ${this.project}; refusing to sync`);
    }
    if (this.programs !== undefined) {
      await this.request("PUT", `/v1/projects/${this.project}/programs`, this.programs);
    }
    const r = await this.request("PUT", `/v1/projects/${this.project}/operations`, this.definitions());
    return r.json();
  }

  async machines(): Promise<{ name: string; online: boolean }[]> {
    const r = await this.request("GET", "/v1/machines");
    return (await r.json()).machines;
  }

  async resume(sessionId: string, options: { maxBatches?: number; onStep?: (step: Step) => void } = {}): Promise<Migration<unknown[]>> {
    checkMaxBatches(options.maxBatches);
    const transport = this.extractionTransport();
    const data = await transport.json<Session>("GET", `/v1/sessions/${sessionId}`);
    if (data.project !== this.project) throw new SonicError("invalid_input", "session belongs to another project");
    const schema = this.outputs.get(data.operation);
    return new Migration(transport, data, (records, jobId) => {
      const value = schema ? schema.safeParse(records) : { success: true as const, data: records };
      if (!value.success || !Array.isArray(value.data)) throw new SonicError("output_invalid", "invalid resumed records", jobId);
      return value.data;
    }, options);
  }

  private extractionTransport(): ExtractionTransport {
    return {
      json: async <T>(method: string, path: string, body?: unknown): Promise<T> => (await this.request(method, path, body)).json(),
      follow: (jobId, onStep) => this.followJob(jobId, onStep),
    };
  }

  private async followJob(jobId: string, onStep?: (step: Step) => void): Promise<unknown> {
    const response = await this.request("GET", `/v1/jobs/${jobId}/events`);
    return (await this.followResponse(response, jobId, onStep)).output;
  }

  private async runJob(name: string, input: unknown, options: RunOptions, batch?: BatchOptions) {
    const machine = options.machine ?? this.machine;
    if (!machine) throw new SonicError("invalid_input", `${name}: no machine given and no default set`);
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;

    const r = await this.request("POST", `/v1/projects/${this.project}/operations/${name}/jobs`, { machine, input, ...(batch ? { batch } : {}) }, headers);
    return this.followResponse(r, undefined, options.onStep);
  }

  private async followResponse(r: Response, jobId?: string, onStep?: (step: Step) => void) {
    try {
      for await (const [event, data] of events(r.body!)) {
        jobId = data.job_id ?? jobId;
        if (event === "step") onStep?.({ n: data.n, description: data.description });
        else if (event === "succeeded") return { output: data.output as unknown, jobId };
        else if (event === "failed" || event === "cancelled") {
          const err = data.error ?? { code: event, message: `job ${event}` };
          throw new SonicError(err.code, err.message, jobId, Array.isArray(data.partial_records) ? data.partial_records : []);
        }
      }
    } catch (e) {
      if (e instanceof SonicError) throw e;
      throw new SonicError("unreachable", `compute-box at ${this.url}: ${e}`, jobId);
    }
    throw new SonicError("machine_disconnected", "the job's stream ended before it finished", jobId);
  }

  protected async request(method: string, path: string, body?: unknown, extraHeaders: Record<string, string> = {}) {
    const headers: Record<string, string> = { ...extraHeaders };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (this.apiKey) headers.Authorization = `Bearer ${this.apiKey}`;
    let r: Response;
    try {
      r = await fetch(this.url + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (e) {
      throw new SonicError("unreachable", `compute-box at ${this.url}: ${e}`);
    }
    if (!r.ok) throw await SonicError.fromResponse(r);
    return r;
  }
}

/** Independent machine installation configuration; syncing it never starts programs. */
export class Machine {
  readonly name: string;
  readonly programs: Record<string, InstalledProgram>;
  private readonly client: MachineClient;

  constructor(options: MachineOptions) {
    this.name = options.name;
    this.programs = options.programs;
    this.client = new MachineClient({ project: "", url: options.url, apiKey: options.apiKey });
  }

  async sync({ allowEmpty = false } = {}): Promise<void> {
    if (!Object.keys(this.programs).length && !allowEmpty) {
      throw new SonicError("invalid_input", "no machine programs declared; use allowEmpty to clear");
    }
    await this.client.syncMachine(this.name, this.programs);
  }
}

class MachineClient extends Sonic {
  async syncMachine(name: string, programs: Record<string, InstalledProgram>) {
    await this.request("PUT", `/v1/machines/${name}/programs`, programs);
  }
}
