package brain

import (
	"context"
	"encoding/json"
	"fmt"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
)

type sequenceFailure struct{ cause error }

func (e *sequenceFailure) Error() string { return e.cause.Error() }
func (e *sequenceFailure) Unwrap() error { return e.cause }

// inspectSequence reduces model round trips for already-understood, read-only
// navigation. Every action still goes through Env and is audited with a screenshot.
// The model sees each group's final view plus explicit screenshot observations.
func inspectSequence(ctx context.Context, t Task, env Env, arguments string, actions *int, clock *jobClock) ([]any, error) {
	var args struct {
		Groups []struct {
			Label   string `json:"label"`
			Actions []struct {
				Tool      string          `json:"tool"`
				Arguments json.RawMessage `json:"arguments"`
			} `json:"actions"`
		} `json:"groups"`
	}
	if err := json.Unmarshal([]byte(arguments), &args); err != nil {
		return nil, fmt.Errorf("invalid sequence JSON")
	}
	if len(args.Groups) < 1 || len(args.Groups) > 8 {
		return nil, fmt.Errorf("provide 1..8 observation groups")
	}
	total := 0
	schemas := map[string]json.RawMessage{}
	for _, raw := range tools() {
		tool := raw.(map[string]any)
		schema, _ := json.Marshal(tool["parameters"])
		schemas[tool["name"].(string)] = schema
	}
	for _, group := range args.Groups {
		if len(group.Actions) < 1 || len(group.Actions) > 12 {
			return nil, fmt.Errorf("each group needs 1..12 actions")
		}
		total += len(group.Actions)
		for _, step := range group.Actions {
			switch step.Tool {
			case "click", "double_click", "type", "key", "scroll", "wait", "screenshot", "zoom":
			default:
				return nil, fmt.Errorf("%q is not allowed in a read-only navigation sequence", step.Tool)
			}
			if _, err := toAction(step.Tool, string(step.Arguments)); err != nil {
				return nil, err
			}
			if err := utils.Validate("sequence_action", schemas[step.Tool], step.Arguments); err != nil {
				return nil, err
			}
		}
	}
	if total > t.MaxSteps-*actions-3 {
		return nil, fmt.Errorf("sequence needs %d actions but only %d remain before yielding; use fewer groups", total, max(0, t.MaxSteps-*actions-3))
	}
	output := []any{}
	for _, group := range args.Groups {
		for i, step := range group.Actions {
			action, _ := toAction(step.Tool, string(step.Arguments))
			*actions = *actions + 1
			result, err := env.Act(ctx, action, "known navigation: "+group.Label)
			if err != nil {
				return nil, &sequenceFailure{err}
			}
			observation := actionOutput("", step.Tool, result, clock)
			if i == len(group.Actions)-1 || step.Tool == "screenshot" || !result.OK {
				output = append(output, map[string]any{"type": "input_text", "text": fmt.Sprintf("Observation: %s (action %d/%d).", group.Label, i+1, len(group.Actions))})
				switch content := observation["output"].(type) {
				case []any:
					output = append(output, content...)
				case string:
					output = append(output, map[string]any{"type": "input_text", "text": content})
				}
			}
			if !result.OK {
				output = append(output, map[string]any{"type": "input_text", "text": "Sequence stopped at the first failed action. Later groups were not executed; inspect this view before continuing."})
				return output, nil
			}
		}
	}
	return output, nil
}
