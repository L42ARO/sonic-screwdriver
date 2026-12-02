// Isolated local evaluation server. Credentials stay in the ignored eval results
// directory; it never changes the normal development database or agent settings.
package main

import (
	"context"
	"encoding/json"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"time"

	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"github.com/L42ARO/sonic-screwdriver/compute-box/server"
)

func main() {
	cfg := server.ConfigFromEnv()
	cfg.Addr = "127.0.0.1:8091"
	cfg.DataDir = filepath.Join("..", "evals", "results", "extraction-runtime")
	if dir := os.Getenv("SONIC_EVAL_DATA_DIR"); dir != "" {
		cfg.DataDir = dir
	}
	cfg.PublicURL = "http://127.0.0.1:8091"
	cfg.JobTimeout = 8 * time.Minute
	cfg.MaxSteps = 100
	if cfg.Reasoning == "" {
		cfg.Reasoning = "low"
	}
	// Keep the configured model and spend cap. Do not silently disable the cap.
	db, err := store.Open(cfg.DataDir)
	if err != nil {
		log.Fatal(err)
	}
	ctx := context.Background()
	key, err := db.CreateAPIKey(ctx, db.DefaultUserID(), "extraction evaluator")
	if err != nil {
		log.Fatal(err)
	}
	token, err := db.IssueMachineToken(ctx, db.DefaultUserID(), "extraction-eval")
	if err != nil {
		log.Fatal(err)
	}
	credentials, _ := json.Marshal(map[string]string{"url": cfg.PublicURL, "api_key": key, "machine_token": token, "machine": "extraction-eval", "model": cfg.Model, "reasoning": cfg.Reasoning})
	if err = os.WriteFile(filepath.Join(cfg.DataDir, "credentials.json"), credentials, 0600); err != nil {
		log.Fatal(err)
	}
	db.Close()
	ctx, cancel := signal.NotifyContext(ctx, os.Interrupt)
	defer cancel()
	if err = server.Run(ctx, server.Options{Config: cfg}); err != nil {
		log.Fatal(err)
	}
}
