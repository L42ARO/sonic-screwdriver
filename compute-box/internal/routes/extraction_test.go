package routes_test

import (
	"context"
	"encoding/json"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/routes"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/brain"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/hub"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/jobs"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
)

type extractionBrain struct{}

func (extractionBrain) Model() string { return "scripted" }
func (extractionBrain) Run(ctx context.Context, task brain.Task, env brain.Env) (json.RawMessage, error) {
	done := task.State.Scratchpad == "next page"
	state := task.State
	state.Scratchpad = "next page"
	if err := env.(brain.StateEnv).SaveState(ctx, state); err != nil {
		return nil, err
	}
	result, _ := json.Marshal(map[string]any{"records": []map[string]string{{"id": "row"}}, "done": done, "reason": "test page boundary"})
	return result, nil
}

func TestSessionHTTPReplayAcknowledgmentAndIsolation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	db, err := store.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	h := hub.New(db)
	owner := newOwner(t, db)
	js := jobs.New(db, h, extractionBrain{}, jobs.Options{ScreensDir: filepath.Join(t.TempDir(), "screens"), JobTimeout: time.Minute, MaxSteps: 10})
	srv := httptest.NewServer(routes.New(routes.Deps{Store: db, Hub: h, Jobs: js}))
	defer srv.Close()
	go fakeAgent(t, ctx, strings.Replace(srv.URL, "http", "ws", 1)+"/v1/agent", owner.machineToken, make(chan string, 100))
	waitFor(t, func() bool { return h.Online(hub.Machine{User: owner.id, Name: "dentist-front-desk"}) })
	defs := `[{"name":"read","description":"Read records","instructions":"Read","input":{"type":"object"},"output":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string"}},"required":["id"]}}}]`
	expect(t, do(t, "PUT", srv.URL+"/v1/projects/p/operations", defs, as(owner)), 200, "read")
	response := body(t, do(t, "POST", srv.URL+"/v1/projects/p/operations/read/sessions", `{"machine":"dentist-front-desk","input":{},"batch":{"limit":2,"key":"id","instruction":"all"}}`, as(owner)))
	var session store.Session
	if err = json.Unmarshal([]byte(response), &session); err != nil || session.ID == "" {
		t.Fatal(response, err)
	}
	base := srv.URL + "/v1/sessions/" + session.ID
	next := func() string {
		t.Helper()
		raw := body(t, do(t, "POST", base+"/next", `{}`, as(owner)))
		var v struct {
			ID string `json:"job_id"`
		}
		json.Unmarshal([]byte(raw), &v)
		if v.ID == "" {
			t.Fatal(raw)
		}
		return v.ID
	}
	id := next()
	waitFor(t, func() bool { j, _ := db.GetJob(ctx, owner.id, id); return j != nil && j.Done() })
	if replay := next(); replay != id {
		t.Fatal("unacknowledged job was not replayed")
	}
	current, _ := db.GetSession(ctx, owner.id, session.ID)
	if current.State.Scratchpad != "" {
		t.Fatal("state advanced before ack")
	}
	bobID, _ := db.EnsureUser(ctx, "bob")
	bob := withCredentials(t, db, testOwner{id: bobID})
	expect(t, do(t, "GET", base, "", as(bob)), 404, "not_found")
	ack := `{"job_id":"` + id + `"}`
	expect(t, do(t, "POST", base+"/ack", ack, as(owner)), 200, "true")
	expect(t, do(t, "POST", base+"/ack", ack, as(owner)), 200, "true")
	second := next()
	if second == id {
		t.Fatal("ack did not advance")
	}
	waitFor(t, func() bool { j, _ := db.GetJob(ctx, owner.id, second); return j != nil && j.Done() })
	expect(t, do(t, "POST", base+"/ack", `{"job_id":"`+second+`"}`, as(owner)), 200, "true")
	expect(t, do(t, "POST", base+"/next", `{}`, as(owner)), 409, "session_completed")
}

type partialExtractionBrain struct{}

func (partialExtractionBrain) Model() string { return "scripted" }
func (partialExtractionBrain) Run(ctx context.Context, task brain.Task, env brain.Env) (json.RawMessage, error) {
	state := task.State
	state.Records = []json.RawMessage{json.RawMessage(`{"id":"kept"}`)}
	state.Scratchpad = "one record captured, source not exhausted"
	if err := env.(brain.StateEnv).SaveState(ctx, state); err != nil {
		return nil, err
	}
	return nil, &brain.Error{Code: "agent_gave_up", Message: "stopped after saving one"}
}

func TestFailedBatchStreamsSavedRecordsAndPartialReceipt(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	db, err := store.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	h := hub.New(db)
	owner := newOwner(t, db)
	service := jobs.New(db, h, partialExtractionBrain{}, jobs.Options{ScreensDir: t.TempDir(), JobTimeout: time.Minute, MaxSteps: 10})
	srv := httptest.NewServer(routes.New(routes.Deps{Store: db, Hub: h, Jobs: service}))
	defer srv.Close()
	go fakeAgent(t, ctx, strings.Replace(srv.URL, "http", "ws", 1)+"/v1/agent", owner.machineToken, make(chan string, 100))
	waitFor(t, func() bool { return h.Online(hub.Machine{User: owner.id, Name: "dentist-front-desk"}) })
	defs := `[{"name":"read","description":"Read records","instructions":"Read","input":{"type":"object"},"output":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string"}},"required":["id"]}}}]`
	expect(t, do(t, "PUT", srv.URL+"/v1/projects/p/operations", defs, as(owner)), 200, "read")
	raw := body(t, do(t, "POST", srv.URL+"/v1/projects/p/operations/read/sessions", `{"machine":"dentist-front-desk","input":{},"batch":{"limit":5,"key":"id"}}`, as(owner)))
	var session store.Session
	json.Unmarshal([]byte(raw), &session)
	base := srv.URL + "/v1/sessions/" + session.ID
	raw = body(t, do(t, "POST", base+"/next", `{}`, as(owner)))
	var next struct {
		ID string `json:"job_id"`
	}
	json.Unmarshal([]byte(raw), &next)
	waitFor(t, func() bool { j, _ := db.GetJob(ctx, owner.id, next.ID); return j != nil && j.Done() })
	// Fresh/replayed terminal streams include the saved records and original failure.
	for i := 0; i < 2; i++ {
		stream := body(t, do(t, "GET", srv.URL+"/v1/jobs/"+next.ID+"/events", "", as(owner)))
		if !strings.Contains(stream, `"partial_records":[{"id":"kept"}]`) || !strings.Contains(stream, "event: failed") {
			t.Fatal("partial output missing", stream)
		}
	}
	expect(t, do(t, "POST", base+"/ack", `{"job_id":"`+next.ID+`"}`, as(owner)), 409, "batch_not_ready")
	expect(t, do(t, "POST", base+"/ack", `{"job_id":"`+next.ID+`","partial":true}`, as(owner)), 200, "true")
	raw = body(t, do(t, "POST", base+"/next", `{}`, as(owner)))
	if !strings.Contains(raw, `"partial_acknowledged":true`) {
		t.Fatal("resume would redeliver already acked failed output", raw)
	}
	current, _ := db.GetSession(ctx, owner.id, session.ID)
	if current.Sequence != 0 || current.State.Scratchpad != "" || current.Status != "active" {
		t.Fatal("failed checkpoint was committed")
	}
}
