package routes_test

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/routes"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/brain"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/hub"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/jobs"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
)

type sdkContractBrain struct {
	mu          sync.Mutex
	partialRuns map[string]int
}

func (*sdkContractBrain) Model() string { return "scripted" }
func (b *sdkContractBrain) Run(ctx context.Context, task brain.Task, env brain.Env) (json.RawMessage, error) {
	var input struct {
		Mode string `json:"mode"`
	}
	json.Unmarshal(task.Input, &input)
	state := task.State
	fail := input.Mode == "partial"
	if fail && task.KeepHistory {
		b.mu.Lock()
		b.partialRuns[task.Project]++
		fail = b.partialRuns[task.Project] == 1
		b.mu.Unlock()
		if !fail && state.Scratchpad != "" {
			return nil, fmt.Errorf("retry inherited failed navigation state")
		}
	}
	step := 1
	if state.Scratchpad == "committed" {
		step = 2
	}
	records := json.RawMessage(fmt.Sprintf(`[{"reference":"R%d","value":%d}]`, step, step+2))
	state.Records = []json.RawMessage{records[1 : len(records)-1]}
	state.Scratchpad = "committed"
	if fail {
		state.Scratchpad = "uncommitted failed navigation"
	}
	if err := env.(brain.StateEnv).SaveState(ctx, state); err != nil {
		return nil, err
	}
	if fail {
		return nil, &brain.Error{Code: "agent_gave_up", Message: "fixture stopped after saving"}
	}
	output, _ := json.Marshal(map[string]any{"records": records, "done": !task.KeepHistory || step == 2 || input.Mode == "partial", "reason": "contract fixture"})
	return output, nil
}

func TestSDKExtractionContracts(t *testing.T) {
	if os.Getenv("SONIC_SDK_CONTRACTS") != "1" {
		t.Skip("set SONIC_SDK_CONTRACTS=1 after building the TypeScript SDK")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	db, err := store.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	h := hub.New(db)
	owner := newOwner(t, db)
	service := jobs.New(db, h, &sdkContractBrain{partialRuns: map[string]int{}}, jobs.Options{ScreensDir: t.TempDir(), JobTimeout: time.Minute, MaxSteps: 10})
	srv := httptest.NewServer(routes.New(routes.Deps{Store: db, Hub: h, Jobs: service}))
	defer srv.Close()
	go fakeAgent(t, ctx, strings.Replace(srv.URL, "http", "ws", 1)+"/v1/agent", owner.machineToken, make(chan string, 100))
	waitFor(t, func() bool { return h.Online(hub.Machine{User: owner.id, Name: "dentist-front-desk"}) })
	for _, client := range []struct {
		name string
		args []string
	}{{"typescript", []string{"node", "tests/backend-contract.mjs"}}, {"go", []string{"go", "run", "./cmd/extraction-contract"}}} {
		t.Run(client.name, func(t *testing.T) {
			cmd := exec.CommandContext(ctx, client.args[0], client.args[1:]...)
			cmd.Dir, _ = filepath.Abs(filepath.Join("..", "..", "..", "sdk", client.name))
			cmd.Env = append(os.Environ(), "SONIC_URL="+srv.URL, "SONIC_API_KEY="+owner.apiKey, "SONIC_MACHINE=dentist-front-desk")
			output, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("SDK contract failed: %v\n%s", err, output)
			}
			t.Log(strings.TrimSpace(string(output)))
		})
	}
}
