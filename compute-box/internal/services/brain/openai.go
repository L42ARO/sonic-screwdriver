package brain

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"strings"
	"time"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/budget"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/hub"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
)

// OpenAI drives the screen with an OpenAI model through the Responses API.
type OpenAI struct {
	client    openAIClient
	model     string
	reasoning string
	ledger    Meter
}

// Meter checks and records model spend per user; *budget.Ledger implements it.
type Meter interface {
	Allow(ctx context.Context, userID int64) error
	Record(ctx context.Context, userID int64, jobID, model string, t budget.Tokens) float64
}

func NewOpenAI(key, model, reasoningEffort string, ledger Meter) (*OpenAI, error) {
	if key == "" {
		return nil, fmt.Errorf("no OpenAI key: set OPENAI_KEY in .env")
	}
	if !budget.KnownModel(model) {
		return nil, fmt.Errorf("no pricing for model %q: the budget cap can't be enforced", model)
	}
	return &OpenAI{
		client:    openAIClient{key: key, http: &http.Client{Timeout: 3 * time.Minute}},
		model:     model,
		reasoning: reasoningEffort,
		ledger:    ledger,
	}, nil
}

func (b *OpenAI) Model() string { return b.model }

const (
	maxTurns         = 80 // model calls per job
	maxNudges        = 2  // replies without a tool call before giving up
	maxFinishRetries = 3  // finish calls whose output doesn't match the schema
)

func (b *OpenAI) Run(ctx context.Context, t Task, env Env) (json.RawMessage, error) {
	first, err := env.Act(ctx, json.RawMessage(`{"action":"screenshot"}`), "initial screenshot")
	if err != nil {
		return nil, err
	}
	if first.Screenshot == nil {
		return nil, fail("agent_gave_up", "the machine returned no screenshot: %s", first.Error)
	}
	clock := newJobClock(time.Now())
	state := t.State

	// Cached prefix first (developer message + tools), then the job, then an append-only
	// conversation. Earlier items are never edited.
	items := []any{
		developerMessage(t.Definition),
		userMessage(t.Input, first.Screenshot.Width, first.Screenshot.Height, first.Screenshot.PNGBase64),
	}
	// Keep complete tool-call pairs and encrypted reasoning between jobs. Bound
	// growth at a job boundary; the explicit scratchpad is the compacted memory.
	historyBytes, _ := json.Marshal(state.History)
	if len(state.History) > 0 && len(historyBytes) < 8*1024*1024 {
		items = nil
		for _, raw := range state.History {
			items = append(items, raw)
		}
		items = append(items, userMessage(t.Input, first.Screenshot.Width, first.Screenshot.Height, first.Screenshot.PNGBase64))
	}
	if len(state.History) > 0 && len(historyBytes) >= 8*1024*1024 {
		items = []any{developerMessage(t.Definition)}
		// Preserve the latest complete exchange: sequence screenshots may not
		// have been interpreted before an automatic yield. Never discard them.
		for _, raw := range state.Recent {
			items = append(items, raw)
		}
		items = append(items, userMessage(t.Input, first.Screenshot.Width, first.Screenshot.Height, first.Screenshot.PNGBase64))
	}
	// The session already owns the last acknowledged history. Persist only notes
	// and draft output during this job, then the new history once at finish.
	state.History = nil
	instruction := fmt.Sprintf("Working notes from the last checkpoint:\n%s", state.Scratchpad)
	if t.Batch != nil {
		instruction += fmt.Sprintf("\nBatch extraction: fill this batch with %d records using save_records unless the entire requested scope is exhausted or this job's execution budget is nearly spent. Do not stop merely because one screen, page, prefix or record is finished. Identity field: %s. Caller scope: %s\nContinue from the last acknowledged checkpoint; do not re-emit acknowledged records. Persist useful progress and the next action with write_scratchpad before finish. The scratchpad and conversation may be compacted between jobs. Only set done=true when the entire caller scope is exhausted, with completion evidence. Missing references do not prove exhaustion. You may finish a smaller batch when screen actions, model turns or job time are running low, even with zero records if searches made documented progress. finish takes only done and reason; saved records are assembled by the server.", t.Batch.Limit, t.Batch.Key, t.Batch.Instruction)
	}
	items = append(items, map[string]any{"type": "message", "role": "user", "content": []any{map[string]any{"type": "input_text", "text": instruction}}})
	if t.Batch != nil {
		items = append(items, map[string]any{"role": "user", "content": "Efficiency: once the read-only navigation path is understood, prefer inspect_sequence over a separate model round trip for every click. Each labeled group should end at a view you need to read. You may plan several independent lookups or known row views together when no intermediate decision is required. Use ordinary tools to discover unfamiliar paths or handle unexpected dialogs. Persist records after inspecting the observations."})
	}
	req := responsesRequest{
		Model:             b.model,
		Tools:             taskTools(t),
		ParallelToolCalls: false,
		Store:             false,
		Include:           []string{"reasoning.encrypted_content"},
		PromptCacheKey:    "sonic:" + t.Project + ":" + t.Definition.Name,
	}
	if b.reasoning != "" {
		req.Reasoning = &reasoning{Effort: b.reasoning}
	}

	actions, nudges, finishRetries := 0, 0, 0
	deadlineWarning := false
	for turn := 0; turn < maxTurns; turn++ {
		if t.Batch != nil {
			if deadline, ok := ctx.Deadline(); ok && time.Until(deadline) < 90*time.Second {
				return yieldBatch(ctx, t, env, &state, items, "Yielded automatically before the job time limit.")
			}
			if turn >= maxTurns-2 || actions >= t.MaxSteps-3 {
				return yieldBatch(ctx, t, env, &state, items, "Yielded automatically before the job turn/action limit.")
			}
		}
		if deadline, ok := ctx.Deadline(); ok && t.Batch != nil && !deadlineWarning && time.Until(deadline) < 90*time.Second {
			items = append(items, map[string]any{"role": "user", "content": "Less than 90 seconds remain in this job. Save captured records and continuation notes, then finish a partial batch immediately. The next job can continue; do not claim exhaustion because time is running out."})
			deadlineWarning = true
		}
		if t.Batch != nil && (turn == maxTurns-5 || actions == t.MaxSteps-3) {
			items = append(items, map[string]any{"role": "user", "content": "You are near this job's execution limit. Save any captured records, update the scratchpad with precise continuation progress, and finish this batch now. Do not claim the source is exhausted merely because this job is ending."})
		}
		if err := b.ledger.Allow(ctx, t.UserID); err != nil {
			if t.Batch != nil && len(state.Records) > 0 {
				return yieldBatch(ctx, t, env, &state, items, "Captured records delivered before stopping at the model budget cap.")
			}
			return nil, fail("budget_exceeded", "%v", err)
		}
		env.Status("thinking")
		req.Input = items
		resp, err := b.client.create(ctx, req)
		if err != nil {
			if ctx.Err() != nil {
				return nil, ctx.Err()
			}
			return nil, fail("agent_gave_up", "model call failed: %v", err)
		}
		u := resp.Usage
		cost := b.ledger.Record(ctx, t.UserID, t.JobID, b.model, budget.Tokens{
			Input: u.InputTokens, Cached: u.InputTokensDetails.CachedTokens,
			CacheWrite: u.InputTokensDetails.CacheWriteTokens,
			Output:     u.OutputTokens, Reasoning: u.OutputTokensDetails.ReasoningTokens,
		})
		log.Printf("brain: %s turn %d: in=%d cached=%d write=%d out=%d cost=$%.5f",
			t.JobID, turn+1, u.InputTokens, u.InputTokensDetails.CachedTokens,
			u.InputTokensDetails.CacheWriteTokens, u.OutputTokens, cost)

		var calls []outputItem
		responseStart := len(items)
		var note []string
		for _, raw := range resp.Output {
			items = append(items, raw) // reasoning, messages and calls go back verbatim
			var it outputItem
			json.Unmarshal(raw, &it)
			switch it.Type {
			case "function_call":
				calls = append(calls, it)
			case "message":
				for _, c := range it.Content {
					if c.Text != "" {
						note = append(note, c.Text)
					}
				}
			}
		}
		if resp.IncompleteDetails != nil && len(calls) == 0 {
			return nil, fail("agent_gave_up", "model stopped early: %s", resp.IncompleteDetails.Reason)
		}
		if len(calls) == 0 {
			nudges++
			if nudges > maxNudges {
				return nil, fail("agent_gave_up", "the model stopped using tools: %s", strings.Join(note, " "))
			}
			items = append(items, map[string]any{"type": "message", "role": "user", "content": []any{
				map[string]any{"type": "input_text", "text": "Continue with a tool call. Call finish when the task is done, or fail if it can't be."},
			}})
			continue
		}

		for _, call := range calls {
			switch call.Name {
			case "inspect_sequence":
				if t.Batch == nil {
					items = append(items, textOutput(call.CallID, "Error: sequences are only available for extraction batches"))
					continue
				}
				output, err := inspectSequence(ctx, t, env, call.Arguments, &actions, clock)
				if err != nil {
					var executionError *sequenceFailure
					if errors.As(err, &executionError) {
						return nil, executionError.Unwrap()
					}
					if ctx.Err() != nil {
						return nil, ctx.Err()
					}
					items = append(items, textOutput(call.CallID, "Sequence not completed: "+err.Error()+" Inspect the current screen before continuing."))
					continue
				}
				items = append(items, map[string]any{"type": "function_call_output", "call_id": call.CallID, "output": output})
			case "read_scratchpad":
				raw, _ := json.Marshal(map[string]any{"text": state.Scratchpad, "saved_records": len(state.Records)})
				items = append(items, textOutput(call.CallID, string(raw)))
			case "read_records":
				records := state.Records
				if records == nil {
					records = []json.RawMessage{}
				}
				raw, _ := json.Marshal(records)
				items = append(items, textOutput(call.CallID, string(raw)))
			case "write_scratchpad":
				var args struct {
					Text string `json:"text"`
				}
				if err := json.Unmarshal([]byte(call.Arguments), &args); err != nil || len(args.Text) > 64000 {
					items = append(items, textOutput(call.CallID, "Error: expected text up to 64000 bytes"))
					continue
				}
				state.Scratchpad = args.Text
				if err := saveState(ctx, env, state); err != nil {
					return nil, err
				}
				items = append(items, textOutput(call.CallID, "Working notes saved."))
			case "save_records":
				var args struct {
					Records []json.RawMessage `json:"records"`
				}
				if err := json.Unmarshal([]byte(call.Arguments), &args); err != nil {
					items = append(items, textOutput(call.CallID, "Error: invalid records JSON"))
					continue
				}
				if err := saveRecords(t, &state, args.Records); err != nil {
					items = append(items, textOutput(call.CallID, "Not saved: "+err.Error()))
					continue
				}
				if err := saveState(ctx, env, state); err != nil {
					return nil, err
				}
				items = append(items, textOutput(call.CallID, fmt.Sprintf("Saved. This batch now contains %d unique records.", len(state.Records))))
			case "finish":
				var args struct {
					Output json.RawMessage `json:"output"`
				}
				json.Unmarshal([]byte(call.Arguments), &args)
				if t.Batch != nil {
					var output map[string]json.RawMessage
					if json.Unmarshal(args.Output, &output) == nil && output != nil {
						records := state.Records
						if records == nil {
							records = []json.RawMessage{}
						}
						output["records"], _ = json.Marshal(records)
						args.Output, _ = json.Marshal(output)
					}
				}
				if err := utils.Validate("output", t.Definition.Output, args.Output); err != nil {
					finishRetries++
					if finishRetries > maxFinishRetries {
						return nil, fail("output_invalid", "%v", err)
					}
					items = append(items, textOutput(call.CallID, "Not accepted: "+err.Error()+" Fix the output and call finish again."))
					continue
				}
				if t.Batch != nil {
					var result struct {
						Done bool `json:"done"`
					}
					json.Unmarshal(args.Output, &result)
					nearLimit := turn >= maxTurns-6 || actions >= t.MaxSteps-5
					if deadline, ok := ctx.Deadline(); ok && time.Until(deadline) < 100*time.Second {
						nearLimit = true
					}
					if !result.Done && len(state.Records) < t.Batch.Limit && !nearLimit {
						items = append(items, textOutput(call.CallID, fmt.Sprintf("Not finished: %d of %d records saved and your reason says the scope is not exhausted. Continue filling this batch. A page/prefix boundary is not a batch limit. Prefer inspect_sequence for understood read-only navigation to reduce round trips. You may yield fewer records near the job's time, turn or action limit.", len(state.Records), t.Batch.Limit)))
						continue
					}
				}
				items = append(items, textOutput(call.CallID, "Batch/job finished. Its output will be delivered to the caller."))
				rememberRecent(&state, items, responseStart, t.KeepHistory)
				state.History = nil
				for _, item := range items {
					if !t.KeepHistory {
						break
					}
					raw, err := json.Marshal(item)
					if err != nil {
						return nil, err
					}
					state.History = append(state.History, raw)
				}
				if _, ok := env.(StateEnv); ok {
					if err := saveState(ctx, env, state); err != nil {
						return nil, err
					}
				}
				return args.Output, nil

			case "fail":
				var args struct{ Code, Reason string }
				json.Unmarshal([]byte(call.Arguments), &args)
				switch args.Code {
				case "not_found", "invalid_input":
				default:
					args.Code = "agent_gave_up"
				}
				return nil, fail(args.Code, "%s", args.Reason)

			default:
				action, err := toAction(call.Name, call.Arguments)
				if err != nil {
					items = append(items, textOutput(call.CallID, "Error: "+err.Error()))
					continue
				}
				actions++
				if actions > t.MaxSteps {
					return nil, fail("agent_gave_up", "reached the limit of %d screen actions", t.MaxSteps)
				}
				res, err := env.Act(ctx, action, strings.Join(note, " "))
				note = nil
				if err != nil {
					return nil, err
				}
				items = append(items, actionOutput(call.CallID, call.Name, res, clock))
			}
		}
		rememberRecent(&state, items, responseStart, t.KeepHistory)
	}
	return nil, fail("agent_gave_up", "reached the limit of %d model turns", maxTurns)
}

// toAction converts a tool call into a local-agent action.
func toAction(name, arguments string) (json.RawMessage, error) {
	var a map[string]any
	if err := json.Unmarshal([]byte(arguments), &a); err != nil {
		return nil, fmt.Errorf("arguments are not valid JSON")
	}
	if a == nil {
		a = map[string]any{}
	}
	switch name {
	case "screenshot", "zoom", "click", "double_click", "type", "key", "scroll", "focus_window", "list_programs", "list_running_applications", "open_program":
	case "wait":
		if ms, _ := a["ms"].(float64); ms > 10000 {
			a["ms"] = 10000
		}
	case "drag":
		a = map[string]any{"from": []any{a["from_x"], a["from_y"]}, "to": []any{a["to_x"], a["to_y"]}}
	default:
		return nil, fmt.Errorf("unknown tool %q", name)
	}
	a["action"] = name
	return json.Marshal(a)
}

func textOutput(callID, text string) map[string]any {
	return map[string]any{"type": "function_call_output", "call_id": callID, "output": text}
}

// actionOutput reports an action's result with the screenshot taken after it, starting
// with how much time has passed (see jobClock).
func actionOutput(callID, tool string, res hub.Result, clock *jobClock) map[string]any {
	timing := clock.observe(time.Now())
	var text string
	switch {
	case !res.OK:
		text = "The action failed (" + res.ErrorCode + "): " + res.Error
	case tool == "list_programs":
		text = "Project programs:"
	case tool == "list_running_applications":
		text = "Running applications and windows:"
	case tool == "zoom" && res.Screenshot != nil && len(res.Screenshot.Region) == 4:
		r := res.Screenshot.Region
		text = fmt.Sprintf("Zoomed view of the region at (%d, %d), %dx%d, shown larger. Coordinates you use stay in full-screenshot space.", r[0], r[1], r[2], r[3])
	default:
		text = "Done. The screen now:"
	}
	if len(res.Data) > 0 {
		text += "\n" + string(res.Data)
	}
	if res.Unsettled {
		text += " (The screen was still changing when this was taken; consider waiting.)"
	}
	text = timing + " " + text
	if res.Screenshot == nil {
		return textOutput(callID, text)
	}
	return map[string]any{
		"type":    "function_call_output",
		"call_id": callID,
		"output": []any{
			map[string]any{"type": "input_text", "text": text},
			imageContent(res.Screenshot.PNGBase64),
		},
	}
}
