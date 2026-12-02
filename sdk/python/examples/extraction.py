"""LedgerDesk batch retrieval or migration into a developer-owned SQLite database.

Set SONIC_API_KEY, SONIC_URL and SONIC_MACHINE; register LedgerDesk's installation
once using Machine/InstalledProgram or the evaluation setup. Then run:

    python extraction.py --batch
    python extraction.py
    python extraction.py --resume ses_...

The caller owns storage and reconciliation. Only acknowledge after commit.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys

from pydantic import BaseModel
from sonic_screwdriver import Sonic, Program


class Transaction(BaseModel):
    id: str
    date: str
    vendor: str
    description: str
    account: str
    department: str
    net: str
    tax: str
    total: str
    status: str
    invoice: str
    due: str
    method: str
    memo: str


async def main(args):
    ledger = Sonic(project="ledgerdesk-migration", machine=os.getenv("SONIC_MACHINE", "demo-machine"),
                   programs={"ledgerdesk": Program(description="LedgerDesk accounting register.")})

    @ledger.operation
    async def transactions() -> list[Transaction]:
        """Extract accounting entries from LedgerDesk.

        Open the registered ledgerdesk program if needed. The posting register has
        vertical and horizontal scrolling. Double-click a row for full Entry and
        Payment details; Escape returns to the same position. Use the entry reference
        as id. Vendors and invoices repeat. Preserve blank memos, zero and negative
        amounts. Read money as decimal strings and dates in ISO format. The footer
        shows the visible rows and total. Track progress and uncertainties in your
        scratchpad; revisit only when useful to resolve gaps or unclear readings.
        """

    try:
        if args.batch:
            await ledger.sync()
            batch = await transactions.batch(limit=10, key="id", instruction="Get the 10 most recent entries by posting date.")
            print(json.dumps([r.model_dump() for r in batch.records], indent=2))
            if batch.partial:
                print(f"Partial result: {batch.error}", file=sys.stderr)
            return
        with sqlite3.connect(args.destination) as destination:
            destination.execute("CREATE TABLE IF NOT EXISTS transactions(id TEXT PRIMARY KEY, record TEXT NOT NULL)")
            destination.execute("CREATE TABLE IF NOT EXISTS receipts(session TEXT, job TEXT, PRIMARY KEY(session,job))")
            if args.resume:
                migration = await ledger.resume(args.resume)
            else:
                await ledger.sync()
                migration = await transactions.migrate(batch_size=10, key="id",
                    instruction="Extract every entry in the register. Reconcile with the displayed total.")
            print(f"Session: {migration.id}", flush=True)
            async for batch in migration:
                # One transaction makes repeated batch delivery safe even if the
                # process exits between committing the destination and acking.
                with destination:
                    if not destination.execute("SELECT 1 FROM receipts WHERE session=? AND job=?", (migration.id, batch.job_id)).fetchone():
                        for record in batch.records:
                            destination.execute("INSERT INTO transactions VALUES(?,?) ON CONFLICT(id) DO UPDATE SET record=excluded.record",
                                                (record.id, record.model_dump_json()))
                        destination.execute("INSERT INTO receipts VALUES(?,?)", (migration.id, batch.job_id))
                await batch.ack()
                print(f"Saved {len(batch.records)} records; complete={batch.done}: {batch.reason}", flush=True)
                if batch.partial:
                    raise batch.error  # records committed; failure remains explicit
    finally:
        await ledger.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--resume", help="Existing migration session ID")
    parser.add_argument("--destination", default=str(Path(__file__).with_name("ledgerdesk.sqlite3")))
    asyncio.run(main(parser.parse_args()))
