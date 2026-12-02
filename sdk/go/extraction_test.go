package sonic

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

type extractionRecord struct {
	Reference string `json:"reference"`
	Value     int    `json:"value"`
}
type extractionFixture struct {
	mu                                  sync.Mutex
	failed, partialAck, completed, done bool
	job, project                        string
	records                             any
	calls                               []string
	bodies                              []map[string]any
}

func newExtractionFixture(t *testing.T) (*extractionFixture, *Operation[struct{}, []extractionRecord]) {
	t.Helper()
	state := &extractionFixture{job: "job_1", project: "test", done: true, records: []extractionRecord{{"r1", 3}}}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		state.mu.Lock()
		defer state.mu.Unlock()
		if r.Header.Get("Authorization") != "Bearer test-key" {
			t.Error("missing API key")
		}
		var body map[string]any
		if r.Body != nil {
			json.NewDecoder(r.Body).Decode(&body)
		}
		state.calls = append(state.calls, r.Method+" "+r.URL.Path)
		state.bodies = append(state.bodies, body)
		write := func(value any) { w.Header().Set("Content-Type", "application/json"); json.NewEncoder(w).Encode(value) }
		session := map[string]any{"id": "ses_1", "project": state.project, "operation": "read", "status": "active"}
		if state.completed {
			session["status"] = "completed"
		}
		switch r.URL.Path {
		case "/v1/projects/test/operations/read/sessions", "/v1/sessions/ses_1":
			write(session)
			return
		case "/v1/sessions/ses_1/next":
			if body["retry"] == true {
				state.failed = false
				state.partialAck = false
				state.job = "job_2"
			}
			write(map[string]any{"job_id": state.job, "partial_acknowledged": state.partialAck})
			return
		case "/v1/sessions/ses_1/ack":
			if body["partial"] == true {
				state.partialAck = true
			} else {
				state.completed = state.done
			}
			write(map[string]bool{"acknowledged": true})
			return
		}
		var output any = map[string]any{"records": state.records, "done": state.done, "reason": "observed end"}
		if r.Method == "POST" && body["batch"] == nil {
			output = state.records
		}
		failure := map[string]string{"code": "agent_gave_up", "message": "stopped after saving"}
		if r.Method == "GET" && r.URL.Path == "/v1/jobs/"+state.job {
			status := "succeeded"
			if state.failed {
				status = "failed"
			}
			write(map[string]any{"job": map[string]any{"project": state.project, "operation": "read", "batch": BatchOptions{Limit: 5}, "session_id": "ses_1", "status": status, "output": output}, "error": failure, "partial_records": state.records})
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "event: step\ndata: {\"n\":1,\"description\":\"read\"}\n\n")
		var data []byte
		event := "succeeded"
		if state.failed {
			event = "failed"
			data, _ = json.Marshal(map[string]any{"job_id": state.job, "error": failure, "partial_records": state.records})
		} else {
			data, _ = json.Marshal(map[string]any{"job_id": state.job, "output": output})
		}
		fmt.Fprintf(w, "event: %s\ndata: %s\n\n", event, data)
	}))
	t.Cleanup(server.Close)
	project := NewProject("test", WithURL(server.URL), WithMachine("desk"), WithAPIKey("test-key"))
	operation := Define[struct{}, []extractionRecord](project, Spec{Name: "read", Description: "Read", Instructions: "Read"})
	return state, operation
}
func (s *extractionFixture) change(fn func()) { s.mu.Lock(); defer s.mu.Unlock(); fn() }

func TestBoundedExtractionAndCallbacks(t *testing.T) {
	state, op := newExtractionFixture(t)
	ctx := context.Background()
	steps := 0
	batch, err := op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"}, OnStep(func(Step) { steps++ }))
	if err != nil {
		t.Fatal(err)
	}
	if batch.Partial() || len(batch.Records) != 1 || batch.Records[0].Value != 3 || steps != 1 {
		t.Fatal("typed records/progress lost")
	}
	state.change(func() {
		if len(state.calls) != 1 || state.bodies[0]["batch"].(map[string]any)["limit"] != float64(5) {
			t.Fatal("batch created a session or lost limit")
		}
	})
	if _, err = op.Batch(ctx, struct{}{}, BatchOptions{Limit: 0, Key: "reference"}); Code(err) != "invalid_input" {
		t.Fatal("invalid limit accepted")
	}
	if _, err = op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference", Instruction: strings.Repeat("é", 8001)}); Code(err) != "invalid_input" {
		t.Fatal("UTF-8 instruction limit not enforced")
	}
	scalar := Define[struct{}, extractionRecord](op.project, Spec{Name: "scalar"})
	if _, err = scalar.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"}); Code(err) != "invalid_input" {
		t.Fatal("scalar accepted")
	}
}

func TestOrdinaryOperationOutputShapeIsUnchanged(t *testing.T) {
	state, op := newExtractionFixture(t)
	records, err := op.Run(context.Background(), struct{}{})
	if err != nil || len(records) != 1 || records[0].Value != 3 {
		t.Fatal("ordinary output changed", err)
	}
	state.change(func() {
		if len(state.calls) != 1 || state.bodies[0]["batch"] != nil {
			t.Fatal("ordinary call gained extraction state")
		}
	})
}

func TestMigrationReplayAckAndCompletion(t *testing.T) {
	state, op := newExtractionFixture(t)
	ctx := context.Background()
	migration, err := op.Migrate(ctx, struct{}{}, MigrationOptions{BatchSize: 5, Key: "reference"})
	if err != nil {
		t.Fatal(err)
	}
	first, err := migration.Next(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = migration.Next(ctx); Code(err) != "batch_unacknowledged" {
		t.Fatal("unacknowledged result skipped")
	}
	resumed, err := op.Resume(ctx, migration.ID, ResumeOptions{})
	if err != nil {
		t.Fatal(err)
	}
	replay, err := resumed.Next(ctx)
	if err != nil || replay.JobID != first.JobID {
		t.Fatal("replay failed", err)
	}
	if err = replay.Ack(ctx); err != nil {
		t.Fatal(err)
	}
	if err = replay.Ack(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err = resumed.Next(ctx); err != io.EOF {
		t.Fatal("completion not recognized", err)
	}
	state.change(func() {
		acks := 0
		for _, path := range state.calls {
			if path == "POST /v1/sessions/ses_1/ack" {
				acks++
			}
		}
		if acks != 1 {
			t.Fatal("ack not idempotent")
		}
	})
}

func TestFailedOutputDeliveryReceiptAndExplicitRetry(t *testing.T) {
	state, op := newExtractionFixture(t)
	ctx := context.Background()
	state.change(func() { state.failed = true })
	migration, err := op.Migrate(ctx, struct{}{}, MigrationOptions{BatchSize: 5, Key: "reference"})
	if err != nil {
		t.Fatal(err)
	}
	partial, err := migration.Next(ctx)
	if err != nil || !partial.Partial() || partial.Done || partial.Records[0].Value != 3 {
		t.Fatal("partial output stranded", err)
	}
	resumed, err := op.Resume(ctx, migration.ID, ResumeOptions{})
	if err != nil {
		t.Fatal(err)
	}
	replay, err := resumed.Next(ctx)
	if err != nil || replay.JobID != partial.JobID {
		t.Fatal("partial replay failed", err)
	}
	if err = replay.Ack(ctx); err != nil {
		t.Fatal(err)
	}
	state.change(func() {
		if state.completed || !state.partialAck {
			t.Fatal("partial ack committed failed checkpoint")
		}
	})
	if _, err = resumed.Next(ctx); Code(err) != "agent_gave_up" {
		t.Fatal("failure hidden")
	}
	again, err := op.Resume(ctx, migration.ID, ResumeOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = again.Next(ctx); Code(err) != "agent_gave_up" {
		t.Fatal("acknowledged partial redelivered")
	}
	again.Retry()
	next, err := again.Next(ctx)
	if err != nil || next.Partial() || next.JobID != "job_2" {
		t.Fatal("explicit retry failed", err)
	}
	if err = next.Ack(ctx); err != nil {
		t.Fatal(err)
	}
}

func TestRecoveryAndInvalidPartialRecords(t *testing.T) {
	state, op := newExtractionFixture(t)
	ctx := context.Background()
	state.change(func() { state.failed = true })
	batch, err := op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"})
	if err != nil || !batch.Partial() {
		t.Fatal("standalone partial lost", err)
	}
	state.change(func() { state.calls = nil; state.bodies = nil })
	recovered, err := op.RecoverBatch(ctx, batch.JobID)
	if err != nil || !recovered.Partial() {
		t.Fatal(err)
	}
	state.change(func() {
		if len(state.calls) != 1 || state.calls[0] != "GET /v1/jobs/job_1" {
			t.Fatal("recovery re-executed job")
		}
	})
	if err = recovered.Ack(ctx); err != nil {
		t.Fatal(err)
	}
	state.change(func() { state.records = []any{} })
	if _, err = op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"}); Code(err) != "agent_gave_up" {
		t.Fatal("empty failure became a batch")
	}
	state.change(func() { state.records = []map[string]any{{"reference": "r1", "value": "bad"}} })
	if _, err = op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"}); Code(err) != "output_invalid" {
		t.Fatal("invalid typed output accepted")
	}
	state.change(func() { state.project = "another" })
	if _, err = op.Resume(ctx, "ses_1", ResumeOptions{}); Code(err) != "invalid_input" {
		t.Fatal("cross-project session accepted")
	}
	if _, err = op.RecoverBatch(ctx, "job_1"); Code(err) != "invalid_input" {
		t.Fatal("cross-project job accepted")
	}
}

func TestMigrationLimitDoesNotQueueAnotherJob(t *testing.T) {
	state, op := newExtractionFixture(t)
	ctx := context.Background()
	state.change(func() { state.done = false })
	migration, err := op.Migrate(ctx, struct{}{}, MigrationOptions{BatchSize: 5, Key: "reference", MaxBatches: 1})
	if err != nil {
		t.Fatal(err)
	}
	reachedLimit := false
	for batch, err := range migration.Batches(ctx) {
		if err != nil {
			reachedLimit = true
			if Code(err) != "migration_limit" {
				t.Fatal(err)
			}
			break
		}
		if err = batch.Ack(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if !reachedLimit {
		t.Fatal("iteration silently ended at its batch limit")
	}
	state.change(func() {
		nexts := 0
		for _, path := range state.calls {
			if path == "POST /v1/sessions/ses_1/next" {
				nexts++
			}
		}
		if nexts != 1 {
			t.Fatal("queued beyond limit")
		}
	})
}

func TestCancelledStreamRetainsRecoveryJobID(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "event: queued\ndata: {\"job_id\":\"job_cancelled\"}\n\nevent: step\ndata: {\"n\":1,\"description\":\"waiting\"}\n\n")
		w.(http.Flusher).Flush()
		<-r.Context().Done()
	}))
	defer server.Close()
	project := NewProject("test", WithURL(server.URL), WithMachine("desk"))
	op := Define[struct{}, []extractionRecord](project, Spec{Name: "read"})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	_, err := op.Batch(ctx, struct{}{}, BatchOptions{Limit: 5, Key: "reference"}, OnStep(func(Step) { cancel() }))
	var failure *Error
	if !errors.As(err, &failure) || failure.Code != "cancelled" || failure.JobID != "job_cancelled" {
		t.Fatalf("lost recoverable job ID: %v", err)
	}
}
