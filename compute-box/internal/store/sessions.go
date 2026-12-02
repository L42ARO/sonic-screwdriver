package store

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
)

// AgentState belongs to execution, not the caller's destination dataset. Records are
// the current job's pending output. History includes encrypted reasoning verbatim.
type AgentState struct {
	Scratchpad string            `json:"scratchpad"`
	History    []json.RawMessage `json:"history,omitempty"`
	Recent     []json.RawMessage `json:"recent,omitempty"`
	Records    []json.RawMessage `json:"records,omitempty"`
}

type BatchOptions struct {
	Limit       int    `json:"limit"`
	Instruction string `json:"instruction"`
	Key         string `json:"key"`
}

type Session struct {
	ID         string          `json:"id"`
	UserID     int64           `json:"-"`
	Project    string          `json:"project"`
	Operation  string          `json:"operation"`
	Machine    string          `json:"machine"`
	Input      json.RawMessage `json:"input"`
	Definition Definition      `json:"definition"`
	Batch      BatchOptions    `json:"batch"`
	State      AgentState      `json:"-"`
	// State is serialized separately inside the stored document, never exposed by API.
	PendingJob string `json:"pending_job"`
	Sequence   int    `json:"sequence"`
	Status     string `json:"status"`
}

type sessionDocument struct {
	Session
	Agent AgentState `json:"agent"`
}

func (s *Store) CreateExecutionSession(ctx context.Context, v *Session) error {
	raw, err := json.Marshal(sessionDocument{Session: *v, Agent: v.State})
	if err != nil {
		return err
	}
	_, err = s.db.ExecContext(ctx, `INSERT INTO execution_sessions(id,user_id,document) VALUES(?,?,?)`, v.ID, v.UserID, string(raw))
	return err
}

func (s *Store) GetSession(ctx context.Context, user int64, id string) (*Session, error) {
	var raw, pending, status string
	var seq int
	err := s.db.QueryRowContext(ctx, `SELECT document,pending_job,sequence,status FROM execution_sessions WHERE user_id=? AND id=?`, user, id).Scan(&raw, &pending, &seq, &status)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var doc sessionDocument
	if err = json.Unmarshal([]byte(raw), &doc); err != nil {
		return nil, err
	}
	v := doc.Session
	v.UserID, v.PendingJob, v.Sequence, v.Status, v.State = user, pending, seq, status, doc.Agent
	return &v, nil
}

func (s *Store) SaveAgentState(ctx context.Context, user int64, job string, state AgentState) error {
	raw, err := json.Marshal(state)
	if err != nil {
		return err
	}
	_, err = s.db.ExecContext(ctx, `UPDATE jobs SET agent_state=? WHERE user_id=? AND id=?`, string(raw), user, job)
	return err
}

// Acknowledge atomically commits continuation state only after output delivery.
// Repeated acknowledgments of an already committed batch are safe.
func (s *Store) Acknowledge(ctx context.Context, user int64, id, job string) error {
	v, err := s.GetSession(ctx, user, id)
	if err != nil {
		return err
	}
	if v == nil {
		return utils.NewError(404, "not_found", "unknown session")
	}
	j, err := s.GetJob(ctx, user, job)
	if err != nil {
		return err
	}
	if j == nil || j.SessionID != id {
		return utils.NewError(404, "not_found", "unknown session job")
	}
	if j.Status != StatusSucceeded {
		return utils.NewError(409, "batch_not_ready", "job has not succeeded")
	}
	if v.PendingJob != job {
		// This job belongs to the session and succeeded; it must have been acked
		// already, since only Acknowledge clears a successful pending job.
		return nil
	}
	var output struct {
		Done bool `json:"done"`
	}
	if err = json.Unmarshal(j.Output, &output); err != nil {
		return err
	}
	v.State = j.State
	v.State.Records = nil
	raw, err := json.Marshal(sessionDocument{Session: *v, Agent: v.State})
	if err != nil {
		return err
	}
	status := "active"
	if output.Done {
		status = "completed"
	}
	res, err := s.db.ExecContext(ctx, `UPDATE execution_sessions SET document=?,pending_job='',sequence=sequence+1,status=? WHERE id=? AND user_id=? AND pending_job=? AND sequence=?`, string(raw), status, id, user, job, v.Sequence)
	if err != nil {
		return err
	}
	n, _ := res.RowsAffected()
	if n != 1 {
		current, readErr := s.GetSession(ctx, user, id)
		if readErr != nil {
			return readErr
		}
		if current != nil && current.PendingJob != job && current.Sequence > v.Sequence {
			return nil
		}
		return utils.NewError(http.StatusConflict, "session_conflict", "session advanced concurrently; reload it")
	}
	return nil
}

// Retry is explicit. Failed jobs may have changed the desktop; begin again from
// the last acknowledged checkpoint, not a speculative partial checkpoint.
func (s *Store) RetrySession(ctx context.Context, user int64, id, job string) error {
	j, err := s.GetJob(ctx, user, job)
	if err != nil {
		return err
	}
	if j == nil || j.SessionID != id || !j.Done() || j.Status == StatusSucceeded {
		return utils.NewError(409, "retry_refused", "only a failed session job can be retried")
	}
	_, err = s.db.ExecContext(ctx, `UPDATE execution_sessions SET pending_job='',sequence=sequence+1 WHERE id=? AND user_id=? AND pending_job=?`, id, user, job)
	return err
}

// AcknowledgePartial records delivery only. A failed job cannot commit speculative
// navigation state or mark its session complete, even when its saved records are valid.
func (s *Store) AcknowledgePartial(ctx context.Context, user int64, id, job string) error {
	session, err := s.GetSession(ctx, user, id)
	if err != nil {
		return err
	}
	if session == nil {
		return utils.NewError(404, "not_found", "unknown session")
	}
	j, err := s.GetJob(ctx, user, job)
	if err != nil {
		return err
	}
	if j == nil || j.SessionID != id {
		return utils.NewError(404, "not_found", "unknown session job")
	}
	if !j.Done() || j.Status == StatusSucceeded || len(j.State.Records) == 0 {
		return utils.NewError(409, "partial_not_ready", "only saved output from a failed/cancelled job can be acknowledged as partial")
	}
	_, err = s.db.ExecContext(ctx, `UPDATE jobs SET partial_acknowledged=1 WHERE id=? AND user_id=?`, job, user)
	return err
}
