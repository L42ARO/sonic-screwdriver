// Package extraction demonstrates caller-owned migration storage. Configure the
// machine installation first; save must commit durable idempotent destination writes.
package extraction

import (
	"context"
	"fmt"
	sonic "github.com/L42ARO/sonic-screwdriver/sdk/go"
	"os"
)

type Transaction struct {
	ID     string `json:"id"`
	Date   string `json:"date"`
	Vendor string `json:"vendor"`
	Total  string `json:"total"`
}

func Migrate(ctx context.Context, sessionID string, save func([]Transaction) error) error {
	machine := os.Getenv("SONIC_MACHINE")
	if machine == "" {
		machine = "demo-machine"
	}
	ledger := sonic.NewProject("ledgerdesk-migration", sonic.WithMachine(machine),
		sonic.WithPrograms(map[string]sonic.Program{"ledgerdesk": {Description: "LedgerDesk accounting register"}}))
	transactions := sonic.Define[struct{}, []Transaction](ledger, sonic.Spec{Name: "transactions", Description: "Read accounting entries",
		Instructions: "Open ledgerdesk if needed. Scroll vertically and horizontally. Double-click a row for full Entry details; Escape returns to the register. Use the entry reference as id, ISO dates, and decimal strings for amounts. Read only fields requested by the output schema. The footer shows the row interval and total. Do not edit records."})
	var migration *sonic.Migration[[]Transaction]
	var err error
	if sessionID != "" {
		migration, err = transactions.Resume(ctx, sessionID, sonic.ResumeOptions{})
	} else {
		if err = ledger.Sync(ctx); err != nil {
			return err
		}
		migration, err = transactions.Migrate(ctx, struct{}{}, sonic.MigrationOptions{BatchSize: 10, Key: "id", Instruction: "Extract every entry and reconcile with the displayed total"})
	}
	if err != nil {
		return err
	}
	fmt.Println("Session:", migration.ID) // persist this ID in the caller's application
	for batch, err := range migration.Batches(ctx) {
		if err != nil {
			return err
		}
		if err = save(batch.Records); err != nil {
			return err
		}
		if err = batch.Ack(ctx); err != nil {
			return err
		}
		if batch.Partial() {
			return batch.Error
		} // data committed; failure stays explicit
	}
	return nil
}
