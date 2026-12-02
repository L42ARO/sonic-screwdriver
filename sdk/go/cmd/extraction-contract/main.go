// Run by compute-box's opt-in SDK contract test, without a model or desktop.
package main

import (
	"context"
	"fmt"
	sonic "github.com/L42ARO/sonic-screwdriver/sdk/go"
	"io"
	"os"
)

type input struct {
	Mode string `json:"mode"`
}
type record struct {
	Reference string `json:"reference"`
	Value     int    `json:"value"`
}

func main() {
	if err := run(); err != nil {
		panic(err)
	}
	fmt.Println("Go backend extraction contract passed")
}
func run() error {
	ctx := context.Background()
	project := sonic.NewProject("go-contract", sonic.WithMachine(os.Getenv("SONIC_MACHINE")))
	read := sonic.Define[input, []record](project, sonic.Spec{Name: "read", Description: "Read", Instructions: "Protocol fixture"})
	if err := project.Sync(ctx); err != nil {
		return err
	}
	normal, err := read.Batch(ctx, input{"normal"}, sonic.BatchOptions{Limit: 2, Key: "reference"})
	if err != nil {
		return err
	}
	if normal.Records[0].Value != 3 {
		return fmt.Errorf("typed record lost")
	}
	failed, err := read.Batch(ctx, input{"partial"}, sonic.BatchOptions{Limit: 2, Key: "reference"})
	if err != nil {
		return err
	}
	if !failed.Partial() {
		return fmt.Errorf("partial not delivered")
	}
	recovered, err := read.RecoverBatch(ctx, failed.JobID)
	if err != nil || len(recovered.Records) != 1 {
		return fmt.Errorf("recovery failed: %v", err)
	}
	migration, err := read.Migrate(ctx, input{"normal"}, sonic.MigrationOptions{BatchSize: 2, Key: "reference"})
	if err != nil {
		return err
	}
	first, err := migration.Next(ctx)
	if err != nil {
		return err
	}
	if _, err = migration.Next(ctx); sonic.Code(err) != "batch_unacknowledged" {
		return fmt.Errorf("unacked output skipped")
	}
	resumed, err := read.Resume(ctx, migration.ID, sonic.ResumeOptions{})
	if err != nil {
		return err
	}
	replay, err := resumed.Next(ctx)
	if err != nil || replay.JobID != first.JobID {
		return fmt.Errorf("replay failed: %v", err)
	}
	if err = replay.Ack(ctx); err != nil {
		return err
	}
	second, err := resumed.Next(ctx)
	if err != nil || !second.Done {
		return fmt.Errorf("continuation failed: %v", err)
	}
	if err = second.Ack(ctx); err != nil {
		return err
	}
	if _, err = resumed.Next(ctx); err != io.EOF {
		return fmt.Errorf("completion not recognized")
	}
	partialMigration, err := read.Migrate(ctx, input{"partial"}, sonic.MigrationOptions{BatchSize: 2, Key: "reference"})
	if err != nil {
		return err
	}
	partial, err := partialMigration.Next(ctx)
	if err != nil || !partial.Partial() {
		return fmt.Errorf("partial migration failed: %v", err)
	}
	if err = partial.Ack(ctx); err != nil {
		return err
	}
	again, err := read.Resume(ctx, partialMigration.ID, sonic.ResumeOptions{})
	if err != nil {
		return err
	}
	if _, err = again.Next(ctx); sonic.Code(err) != "agent_gave_up" {
		return fmt.Errorf("failed receipt lost")
	}
	again.Retry()
	retried, err := again.Next(ctx)
	if err != nil || retried.Partial() || !retried.Done {
		return fmt.Errorf("retry failed: %v", err)
	}
	return retried.Ack(ctx)
}
