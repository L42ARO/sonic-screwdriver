package store

import (
	"context"
	"encoding/json"
	"testing"
)

func TestExtractionAcknowledgmentSurvivesRestart(t *testing.T) {
	dir := t.TempDir()
	ctx := context.Background()
	db, err := Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	owner := db.DefaultUserID()
	session := &Session{ID: "ses_test", UserID: owner, Project: "p", Operation: "read", Machine: "m", Input: json.RawMessage(`{}`), Status: "active"}
	if err = db.CreateExecutionSession(ctx, session); err != nil {
		t.Fatal(err)
	}
	j := &Job{ID: "job_test", UserID: owner, Project: "p", Operation: "read", Machine: "m", Input: json.RawMessage(`{}`), Status: StatusQueued, SessionID: session.ID}
	if err = db.CreateJob(ctx, j); err != nil {
		t.Fatal(err)
	}
	duplicate := *j
	duplicate.ID = "job_second"
	if err = db.CreateJob(ctx, &duplicate); err == nil {
		t.Fatal("two pending jobs were accepted")
	}
	if err = db.Acknowledge(ctx, owner, session.ID, j.ID); err == nil {
		t.Fatal("acknowledged unfinished output")
	}
	state := AgentState{Scratchpad: "rows 1-10 read; continue at 11", History: []json.RawMessage{json.RawMessage(`{"type":"message","role":"user","content":"continue"}`)}, Records: []json.RawMessage{json.RawMessage(`{"id":"a"}`)}}
	if err = db.SaveAgentState(ctx, owner, j.ID, state); err != nil {
		t.Fatal(err)
	}
	j.Status = StatusSucceeded
	j.Output = json.RawMessage(`{"records":[{"id":"a"}],"done":false,"reason":"batch full"}`)
	if err = db.FinishJob(ctx, j); err != nil {
		t.Fatal(err)
	}
	db.Close()
	db, err = Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	pending, _ := db.GetSession(ctx, owner, session.ID)
	if pending.PendingJob != j.ID || pending.State.Scratchpad != "" {
		t.Fatal("checkpoint advanced before ack")
	}
	other, _ := db.EnsureUser(ctx, "other")
	if err = db.Acknowledge(ctx, other, session.ID, j.ID); err == nil {
		t.Fatal("cross-user ack accepted")
	}
	if err = db.Acknowledge(ctx, owner, session.ID, j.ID); err != nil {
		t.Fatal(err)
	}
	if err = db.Acknowledge(ctx, owner, session.ID, j.ID); err != nil {
		t.Fatal("ack not idempotent", err)
	}
	current, _ := db.GetSession(ctx, owner, session.ID)
	if current.Sequence != 1 || current.PendingJob != "" || current.State.Scratchpad != state.Scratchpad || len(current.State.History) != 1 || len(current.State.Records) != 0 {
		t.Fatalf("bad committed state: %+v", current)
	}
}

func TestPartialReceiptPersistsWithoutAdvancingCheckpoint(t *testing.T) {
	dir := t.TempDir()
	ctx := context.Background()
	db, err := Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	owner := db.DefaultUserID()
	session := &Session{ID: "partial_session", UserID: owner, Project: "p", Operation: "read", Machine: "m", Input: json.RawMessage(`{}`), Status: "active"}
	if err = db.CreateExecutionSession(ctx, session); err != nil {
		t.Fatal(err)
	}
	job := &Job{ID: "partial_job", UserID: owner, Project: "p", Operation: "read", Machine: "m", Input: json.RawMessage(`{}`), Status: StatusQueued, SessionID: session.ID}
	if err = db.CreateJob(ctx, job); err != nil {
		t.Fatal(err)
	}
	if err = db.AcknowledgePartial(ctx, owner, session.ID, job.ID); err == nil {
		t.Fatal("running job accepted as partial")
	}
	draft := AgentState{Scratchpad: "not a committed checkpoint", Records: []json.RawMessage{json.RawMessage(`{"id":"kept"}`)}}
	if err = db.SaveAgentState(ctx, owner, job.ID, draft); err != nil {
		t.Fatal(err)
	}
	job.Status = StatusFailed
	job.ErrorCode = "agent_gave_up"
	if err = db.FinishJob(ctx, job); err != nil {
		t.Fatal(err)
	}
	other, _ := db.EnsureUser(ctx, "other")
	if err = db.AcknowledgePartial(ctx, other, session.ID, job.ID); err == nil {
		t.Fatal("cross-user receipt accepted")
	}
	if err = db.AcknowledgePartial(ctx, owner, session.ID, job.ID); err != nil {
		t.Fatal(err)
	}
	if err = db.AcknowledgePartial(ctx, owner, session.ID, job.ID); err != nil {
		t.Fatal(err)
	}
	db.Close()
	db, err = Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	saved, err := db.GetJob(ctx, owner, job.ID)
	if err != nil {
		t.Fatal(err)
	}
	current, err := db.GetSession(ctx, owner, session.ID)
	if err != nil {
		t.Fatal(err)
	}
	if !saved.PartialAcknowledged || saved.Status != StatusFailed || len(saved.State.Records) != 1 {
		t.Fatal("failed output/receipt lost")
	}
	if current.Sequence != 0 || current.State.Scratchpad != "" || current.PendingJob != job.ID || current.Status != "active" {
		t.Fatal("failed navigation checkpoint was committed")
	}
	if err = db.RetrySession(ctx, owner, session.ID, job.ID); err != nil {
		t.Fatal(err)
	}
	current, _ = db.GetSession(ctx, owner, session.ID)
	if current.PendingJob != "" || current.State.Scratchpad != "" {
		t.Fatal("retry inherited speculative failed state")
	}
}
