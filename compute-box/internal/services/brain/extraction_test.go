package brain

import (
	"encoding/json"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"testing"
)

func TestSavedRecordsValidateBeforeReplacingDraft(t *testing.T) {
	task := Task{Batch: &store.BatchOptions{Limit: 2, Key: "id"}, Definition: store.Definition{Output: json.RawMessage(`{"type":"object","properties":{"records":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string"},"amount":{"type":"number"}},"required":["id","amount"]}},"done":{"type":"boolean"},"reason":{"type":"string"}},"required":["records","done","reason"]}`)}}
	var state store.AgentState
	save := func(raw string) error { return saveRecords(task, &state, []json.RawMessage{json.RawMessage(raw)}) }
	if err := save(`{"id":"a","amount":1}`); err != nil {
		t.Fatal(err)
	}
	if err := save(`{"id":"a","amount":2}`); err != nil {
		t.Fatal(err)
	}
	if len(state.Records) != 1 || string(state.Records[0]) != `{"id":"a","amount":2}` {
		t.Fatal("identity upsert failed")
	}
	if err := save(`{"id":"a","amount":"unreadable"}`); err == nil {
		t.Fatal("schema-invalid replacement accepted")
	}
	if string(state.Records[0]) != `{"id":"a","amount":2}` {
		t.Fatal("invalid replacement corrupted draft")
	}
	if err := save(`{"amount":3}`); err == nil {
		t.Fatal("missing identity accepted")
	}
	if err := save(`{"id":"b","amount":3}`); err != nil {
		t.Fatal(err)
	}
	if err := save(`{"id":"c","amount":4}`); err == nil {
		t.Fatal("batch limit ignored")
	}
	if len(state.Records) != 2 {
		t.Fatal("rejected record changed draft")
	}
}
