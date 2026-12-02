package jobs

import (
	"context"
	"encoding/json"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
)

// batchDefinition wraps the original array schema without breaking local $defs.
func batchDefinition(def store.Definition, batch *store.BatchOptions) (store.Definition, error) {
	var schema map[string]any
	if err := json.Unmarshal(def.Output, &schema); err != nil {
		return def, err
	}
	if schema["type"] != "array" {
		return def, utils.NewError(422, "invalid_input", "batch operations must return an array of records")
	}
	if batch.Limit < 1 || batch.Limit > 500 || len(batch.Instruction) > 16000 || batch.Key == "" {
		return def, utils.NewError(422, "invalid_input", "batch requires limit 1..500, a record key, and instruction up to 16000 characters")
	}
	if minimum, ok := schema["minItems"].(float64); ok && minimum > 0 {
		return def, utils.NewError(422, "invalid_input", "batch output must permit empty/partial batches; remove minItems")
	}
	if maximum, ok := schema["maxItems"].(float64); ok && maximum < float64(batch.Limit) {
        return def,utils.NewError(422,"invalid_input","batch limit exceeds the operation's maximum record count")
	}
    schema["maxItems"]=batch.Limit
	output := map[string]any{"type": "object", "properties": map[string]any{
		"records": schema, "done": map[string]any{"type": "boolean"}, "reason": map[string]any{"type": "string", "minLength": 1},
	}, "required": []string{"records", "done", "reason"}, "additionalProperties": false}
	if defs, ok := schema["$defs"]; ok {
		output["$defs"] = defs
	}
	def.Output, _ = json.Marshal(output)
	return def, nil
}

func (s *Service) CreateSession(ctx context.Context, user int64, project, operation, machine string, input json.RawMessage, batch store.BatchOptions) (*store.Session, error) {
	def, err := s.store.GetOperation(ctx, user, project, operation)
	if err != nil {
		return nil, err
	}
	if def == nil {
		return nil, utils.NewError(404, "unknown_operation", "unknown operation")
	}
	if _, err = batchDefinition(*def, &batch); err != nil {
		return nil, err
	}
	if len(input) == 0 {
		input = json.RawMessage(`{}`)
	}
	if err = utils.Validate("input", def.Input, input); err != nil {
		return nil, utils.NewError(422, "invalid_input", err.Error())
	}
	if machine == "" {
		return nil, utils.NewError(422, "invalid_input", "machine is required")
	}
	v := &store.Session{ID: utils.NewID("ses"), UserID: user, Project: project, Operation: operation, Machine: machine, Input: input, Definition: *def, Batch: batch, Status: "active"}
	if err = s.store.CreateExecutionSession(ctx, v); err != nil {
		return nil, err
	}
	return v, nil
}

func (s *Service) NextSession(ctx context.Context, user int64, id string, retry bool) (*store.Job, error) {
	s.sessionMu.Lock()
	defer s.sessionMu.Unlock()
	v, err := s.store.GetSession(ctx, user, id)
	if err != nil {
		return nil, err
	}
	if v == nil {
		return nil, utils.NewError(404, "not_found", "unknown session")
	}
	if v.Status == "completed" {
		return nil, utils.NewError(409, "session_completed", "session is complete")
	}
	if v.PendingJob != "" {
		j, err := s.store.GetJob(ctx, user, v.PendingJob)
		if err != nil {
			return nil, err
		}
		if j == nil {
			return nil, utils.NewError(409, "session_conflict", "pending job is missing")
		}
		if !retry || j == nil || !j.Done() || j.Status == store.StatusSucceeded {
			return j, nil
		}
		if err = s.store.RetrySession(ctx, user, id, j.ID); err != nil {
			return nil, err
		}
	}
	return s.Submit(ctx, user, Submission{Project: v.Project, Operation: v.Operation, Machine: v.Machine, Input: v.Input,
		Batch: &v.Batch, SessionID: id, Snapshot: &v.Definition, State: v.State})
}
