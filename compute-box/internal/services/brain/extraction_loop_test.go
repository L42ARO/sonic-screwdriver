package brain

import (
	"context"
	"encoding/json"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/budget"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/hub"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

type extractionMeter struct{}

func (extractionMeter) Allow(context.Context, int64) error { return nil }
func (extractionMeter) Record(context.Context, int64, string, string, budget.Tokens) float64 {
	return 0
}

type transportFunc func(*http.Request) (*http.Response, error)

func (f transportFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

type extractionEnv struct {
	state  store.AgentState
	calls  int
	failAt int
}

func (e *extractionEnv) Act(context.Context, json.RawMessage, string) (hub.Result, error) {
	e.calls++
	return hub.Result{OK: e.failAt == 0 || e.calls != e.failAt, Screenshot: &hub.Shot{Width: 1, Height: 1, PNGBase64: "test"}}, nil
}
func (e *extractionEnv) Status(string) {}
func (e *extractionEnv) SaveState(_ context.Context, state store.AgentState) error {
	e.state = state
	return nil
}

func TestExtractionLoopRejectsPrematureYieldAndCarriesHistory(t *testing.T) {
	calls := []struct{ name, args string }{
		{"save_records", `{"records":[{"id":"a"}]}`},
		{"finish", `{"output":{"done":false,"reason":"one row read"}}`},
		{"save_records", `{"records":[{"id":"b"}]}`},
		{"write_scratchpad", `{"text":"Rows a and b saved; continue at c"}`},
		{"finish", `{"output":{"done":false,"reason":"batch full"}}`},
	}
	index := 0
	client := &http.Client{Transport: transportFunc(func(r *http.Request) (*http.Response, error) {
		raw, _ := io.ReadAll(r.Body)
		if index == 2 && !strings.Contains(string(raw), "Not finished:") {
			t.Fatal("premature yield was accepted")
		}
		call := calls[index]
		index++
		output := []any{map[string]any{"type": "reasoning", "encrypted_content": "sealed"}, map[string]any{"type": "function_call", "call_id": call.name + string(rune('0'+index)), "name": call.name, "arguments": call.args}}
		body, _ := json.Marshal(map[string]any{"output": output})
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(string(body))), Header: http.Header{}}, nil
	})}
	b := &OpenAI{client: openAIClient{key: "test", http: client}, model: "gpt-6-luna", ledger: extractionMeter{}}
	task := Task{KeepHistory: true, Batch: &store.BatchOptions{Limit: 2, Key: "id"}, MaxSteps: 100, Input: json.RawMessage(`{}`), Definition: store.Definition{Output: json.RawMessage(`{"type":"object","properties":{"records":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string"}},"required":["id"]}},"done":{"type":"boolean"},"reason":{"type":"string"}},"required":["records","done","reason"]}`)}}
	env := &extractionEnv{}
	output, err := b.Run(context.Background(), task, env)
	if err != nil {
		t.Fatal(err)
	}
	var result struct {
		Records []json.RawMessage `json:"records"`
	}
	json.Unmarshal(output, &result)
	if len(result.Records) != 2 || index != len(calls) || env.state.Scratchpad == "" {
		t.Fatal("incomplete extraction", string(output))
	}
	history, _ := json.Marshal(env.state.History)
	if !strings.Contains(string(history), "sealed") || !strings.Contains(string(history), "function_call_output") {
		t.Fatal("continuous reasoning/tool history lost")
	}
}

func TestNavigationSequenceStopsAndRespectsActionBudget(t *testing.T) {
	args := `{"groups":[{"label":"first","actions":[{"tool":"click","arguments":{"x":1,"y":1}}]},{"label":"second","actions":[{"tool":"key","arguments":{"keys":"enter"}},{"tool":"screenshot","arguments":{}}]},{"label":"unexecuted","actions":[{"tool":"screenshot","arguments":{}}]}]}`
	env := &extractionEnv{failAt: 2}
	actions := 0
	output, err := inspectSequence(context.Background(), Task{MaxSteps: 20}, env, args, &actions, newJobClock(time.Now()))
	if err != nil || actions != 2 || env.calls != 2 {
		t.Fatalf("sequence did not stop: %v %d", err, actions)
	}
	raw, _ := json.Marshal(output)
	if !strings.Contains(string(raw), "Later groups were not executed") {
		t.Fatal("partial coverage not explained")
	}
	env = &extractionEnv{}
	actions = 0
	if _, err = inspectSequence(context.Background(), Task{MaxSteps: 5}, env, args, &actions, newJobClock(time.Now())); err == nil || env.calls != 0 {
		t.Fatal("over-budget sequence was started")
	}
}

func TestTimeLimitYieldsSavedOutputWithoutAnotherModelCall(t *testing.T) {
	task := Task{KeepHistory: true, Batch: &store.BatchOptions{Limit: 2, Key: "id"}, MaxSteps: 100, Input: json.RawMessage(`{}`), State: store.AgentState{Records: []json.RawMessage{json.RawMessage(`{"id":"a"}`)}}, Definition: store.Definition{Output: json.RawMessage(`{"type":"object","properties":{"records":{"type":"array","items":{"type":"object"}},"done":{"type":"boolean"},"reason":{"type":"string"}},"required":["records","done","reason"]}`)}}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	b := &OpenAI{} // any attempt to call a model would fail this test
	env := &extractionEnv{}
	output, err := b.Run(ctx, task, env)
	if err != nil {
		t.Fatal(err)
	}
	var result struct {
		Records []json.RawMessage `json:"records"`
		Done    bool              `json:"done"`
	}
	json.Unmarshal(output, &result)
	if len(result.Records) != 1 || result.Done || !strings.Contains(env.state.Scratchpad, "Automatically yielded") || len(env.state.History) == 0 {
		t.Fatal("saved partial output was not checkpointed", string(output))
	}
}
