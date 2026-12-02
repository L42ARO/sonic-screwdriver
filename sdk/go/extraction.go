package sonic

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"iter"
	"strings"
)

// BatchOptions bounds one extraction job. Key is a stable source identity field.
type BatchOptions struct {
	Limit       int    `json:"limit"`
	Key         string `json:"key"`
	Instruction string `json:"instruction"`
}

type MigrationOptions struct {
	BatchSize   int
	Key         string
	Instruction string
	MaxBatches  int // zero defaults to 1000, per iterator
}

type ResumeOptions struct{ MaxBatches int }

// Batch records are caller-owned output. Error remains set for a failed job's saved
// partial output; returning such a batch does not turn the job into a success.
type Batch[O any] struct {
	Records      O
	JobID        string
	Done         bool
	Reason       string
	Error        *Error
	acknowledged bool
	acknowledge  func(context.Context) error
}

func (b *Batch[O]) Partial() bool      { return b.Error != nil }
func (b *Batch[O]) Acknowledged() bool { return b.acknowledged }

// Ack records delivery after destination commit. Failed output does not advance
// navigation state. Delivery is at least once; upsert by source identity.
func (b *Batch[O]) Ack(ctx context.Context) error {
	if b.acknowledged {
		return nil
	}
	if b.acknowledge != nil {
		if err := b.acknowledge(ctx); err != nil {
			return err
		}
	}
	b.acknowledged = true
	return nil
}

type extractionSession struct {
	ID        string `json:"id"`
	Project   string `json:"project"`
	Operation string `json:"operation"`
	Status    string `json:"status"`
}

func validBatch(o BatchOptions) error {
	if o.Limit < 1 || o.Limit > 500 || strings.TrimSpace(o.Key) == "" || len(o.Instruction) > 16000 {
		return newError("invalid_input", "limit must be 1..500, key nonblank, and instruction at most 16000 UTF-8 bytes")
	}
	return nil
}
func maxBatches(value int) (int, error) {
	if value < 0 {
		return 0, newError("invalid_input", "MaxBatches cannot be negative")
	}
	if value == 0 {
		value = 1000
	}
	return value, nil
}
func (p *Project) requestJSON(ctx context.Context, method, path string, body, out any) error {
	response, err := p.request(ctx, method, path, body, nil)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if err = json.NewDecoder(response.Body).Decode(out); err != nil {
		return newError("unreachable", "invalid JSON response: %v", err)
	}
	return nil
}
func (op *Operation[I, O]) requireArray() error {
	if op.Definition.Output == nil || op.Definition.Output.Type != "array" {
		return newError("invalid_input", "batch operations must return a slice of records")
	}
	return nil
}
func partialFailure(err error) *Error {
	var failure *Error
	if errors.As(err, &failure) {
		var records []json.RawMessage
		if json.Unmarshal(failure.PartialRecords, &records) == nil && len(records) > 0 {
			return failure
		}
	}
	return nil
}
func decodeBatch[O any](raw json.RawMessage, jobID string, failure *Error) (*Batch[O], error) {
	var records json.RawMessage
	var done bool
	var reason string
	if failure != nil {
		records = failure.PartialRecords
		reason = failure.Message
	} else {
		var envelope struct {
			Records json.RawMessage `json:"records"`
			Done    *bool           `json:"done"`
			Reason  *string         `json:"reason"`
		}
		if err := json.Unmarshal(raw, &envelope); err != nil || envelope.Done == nil || envelope.Reason == nil {
			return nil, &Error{Code: "output_invalid", Message: "invalid batch envelope", JobID: jobID}
		}
		records, done, reason = envelope.Records, *envelope.Done, *envelope.Reason
	}
	if !strings.HasPrefix(strings.TrimSpace(string(records)), "[") {
		return nil, &Error{Code: "output_invalid", Message: "records must be an array", JobID: jobID}
	}
	var out O
	if err := json.Unmarshal(records, &out); err != nil {
		return nil, &Error{Code: "output_invalid", Message: err.Error(), JobID: jobID}
	}
	return &Batch[O]{Records: out, JobID: jobID, Done: done, Reason: reason, Error: failure}, nil
}

func (op *Operation[I, O]) Batch(ctx context.Context, input I, batch BatchOptions, opts ...RunOption) (*Batch[O], error) {
	if err := op.requireArray(); err != nil {
		return nil, err
	}
	if err := validBatch(batch); err != nil {
		return nil, err
	}
	var options runOptions
	for _, option := range opts {
		option(&options)
	}
	options.batch = &batch
	raw, jobID, err := op.project.runJob(ctx, op.Definition.Name, input, options)
	failure := partialFailure(err)
	if err != nil && failure == nil {
		return nil, err
	}
	return decodeBatch[O](raw, jobID, failure)
}

// Migration carries continuation state across bounded jobs. Use one goroutine per
// iterator. Next starts work only when the previous delivery has been acknowledged.
type Migration[O any] struct {
	ID        string
	project   *Project
	previous  *Batch[O]
	delivered int
	max       int
	retry     bool
	onStep    func(Step)
}

func (op *Operation[I, O]) Migrate(ctx context.Context, input I, config MigrationOptions, opts ...RunOption) (*Migration[O], error) {
	if err := op.requireArray(); err != nil {
		return nil, err
	}
	batch := BatchOptions{Limit: config.BatchSize, Key: config.Key, Instruction: config.Instruction}
	if err := validBatch(batch); err != nil {
		return nil, err
	}
	max, err := maxBatches(config.MaxBatches)
	if err != nil {
		return nil, err
	}
	var options runOptions
	for _, option := range opts {
		option(&options)
	}
	if options.idempotencyKey != "" {
		return nil, newError("invalid_input", "session delivery handles retries; IdempotencyKey is only for individual jobs")
	}
	machine := options.machine
	if machine == "" {
		machine = op.project.Machine
	}
	if machine == "" {
		return nil, newError("invalid_input", "machine is required")
	}
	var session extractionSession
	err = op.project.requestJSON(ctx, "POST", "/v1/projects/"+op.project.Name+"/operations/"+op.Definition.Name+"/sessions", map[string]any{"machine": machine, "input": input, "batch": batch}, &session)
	if err != nil {
		return nil, err
	}
	return &Migration[O]{ID: session.ID, project: op.project, max: max, onStep: options.onStep}, nil
}

func resumeMigration[O any](ctx context.Context, p *Project, id, operation string, config ResumeOptions, opts ...RunOption) (*Migration[O], error) {
	max, err := maxBatches(config.MaxBatches)
	if err != nil {
		return nil, err
	}
	var session extractionSession
	if err = p.requestJSON(ctx, "GET", "/v1/sessions/"+id, nil, &session); err != nil {
		return nil, err
	}
	if session.Project != p.Name || operation != "" && session.Operation != operation {
		return nil, newError("invalid_input", "session belongs to another project/operation")
	}
	var options runOptions
	for _, option := range opts {
		option(&options)
	}
	return &Migration[O]{ID: id, project: p, max: max, onStep: options.onStep}, nil
}
func (op *Operation[I, O]) Resume(ctx context.Context, id string, config ResumeOptions, opts ...RunOption) (*Migration[O], error) {
	if err := op.requireArray(); err != nil {
		return nil, err
	}
	return resumeMigration[O](ctx, op.project, id, op.Definition.Name, config, opts...)
}

// Resume without an operation decodes records as maps. Prefer Operation.Resume for
// the declared slice type and operation-scope validation.
func (p *Project) Resume(ctx context.Context, id string, config ResumeOptions, opts ...RunOption) (*Migration[[]map[string]any], error) {
	return resumeMigration[[]map[string]any](ctx, p, id, "", config, opts...)
}
func (m *Migration[O]) Retry() { m.retry = true }
func (m *Migration[O]) Next(ctx context.Context) (*Batch[O], error) {
	if m.previous != nil {
		if !m.previous.acknowledged {
			return nil, newError("batch_unacknowledged", "save and acknowledge the previous batch")
		}
		if m.previous.Done {
			return nil, io.EOF
		}
		if m.previous.Error != nil && !m.retry {
			return nil, m.previous.Error
		}
	}
	var session extractionSession
	if err := m.project.requestJSON(ctx, "GET", "/v1/sessions/"+m.ID, nil, &session); err != nil {
		return nil, err
	}
	if session.Status == "completed" {
		return nil, io.EOF
	}
	if m.delivered >= m.max {
		return nil, newError("migration_limit", "reached %d batches; session %s remains resumable", m.max, m.ID)
	}
	var next struct {
		JobID               string `json:"job_id"`
		PartialAcknowledged bool   `json:"partial_acknowledged"`
	}
	if err := m.project.requestJSON(ctx, "POST", "/v1/sessions/"+m.ID+"/next", map[string]bool{"retry": m.retry}, &next); err != nil {
		return nil, err
	}
	m.retry = false
	raw, _, err := m.project.followJob(ctx, next.JobID, m.onStep)
	failure := partialFailure(err)
	if err != nil && (failure == nil || next.PartialAcknowledged) {
		return nil, err
	}
	batch, err := decodeBatch[O](raw, next.JobID, failure)
	if err != nil {
		return nil, err
	}
	batch.acknowledge = m.project.batchReceipt(m.ID, next.JobID, failure != nil)
	m.previous = batch
	m.delivered++
	return batch, nil
}
func (m *Migration[O]) Batches(ctx context.Context) iter.Seq2[*Batch[O], error] {
	return func(yield func(*Batch[O], error) bool) {
		for {
			batch, err := m.Next(ctx)
			if errors.Is(err, io.EOF) {
				return
			}
			if !yield(batch, err) || err != nil {
				return
			}
		}
	}
}
func (p *Project) batchReceipt(session, job string, partial bool) func(context.Context) error {
	return func(ctx context.Context) error {
		body := map[string]any{"job_id": job}
		if partial {
			body["partial"] = true
		}
		var response any
		return p.requestJSON(ctx, "POST", "/v1/sessions/"+session+"/ack", body, &response)
	}
}
func (op *Operation[I, O]) RecoverBatch(ctx context.Context, jobID string) (*Batch[O], error) {
	if err := op.requireArray(); err != nil {
		return nil, err
	}
	var response struct {
		Job struct {
			Project   string          `json:"project"`
			Operation string          `json:"operation"`
			Batch     *BatchOptions   `json:"batch"`
			Status    string          `json:"status"`
			Output    json.RawMessage `json:"output"`
			SessionID string          `json:"session_id"`
		} `json:"job"`
		Error          *struct{ Code, Message string } `json:"error"`
		PartialRecords json.RawMessage                 `json:"partial_records"`
	}
	if err := op.project.requestJSON(ctx, "GET", "/v1/jobs/"+jobID, nil, &response); err != nil {
		return nil, err
	}
	job := response.Job
	if job.Project != op.project.Name || job.Operation != op.Definition.Name || job.Batch == nil {
		return nil, newError("invalid_input", "job does not belong to this batch operation")
	}
	var failure *Error
	switch job.Status {
	case "succeeded":
	case "failed", "cancelled":
		failure = &Error{Code: job.Status, Message: "job did not finish", JobID: jobID, PartialRecords: response.PartialRecords}
		if response.Error != nil {
			failure.Code, failure.Message = response.Error.Code, response.Error.Message
		}
		if partialFailure(failure) == nil {
			return nil, failure
		}
	default:
		return nil, newError("job_not_ready", "job is still running")
	}
	batch, err := decodeBatch[O](job.Output, jobID, failure)
	if err != nil {
		return nil, err
	}
	if job.SessionID != "" {
		batch.acknowledge = op.project.batchReceipt(job.SessionID, jobID, failure != nil)
	}
	return batch, nil
}
