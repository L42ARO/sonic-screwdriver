"""Rebuild the deterministic, entirely fictional migration-target seed files.

Run from any directory. --check verifies committed seeds without writing them.
These files are evaluator ground truth, never an extraction interface for the agent.
"""
import argparse
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent


def ledger_records():
    vendors = ["Aster Paper Co.", "Westbridge Utilities", "Morrow Equipment", "Aster Paper Co.",
               "Cedar Freight", "Northbank Rentals", "Quill Office Supply", "Copperline Services"]
    descriptions = ["Office supplies - monthly order", "Service agreement renewal", "Replacement parts",
                    "Delivery charges", "Quarterly maintenance", "Refund for returned materials"]
    records = []
    for i in range(384):
        posted = date(2025, 1, 1) + timedelta(days=i % 365)
        net = Decimal(0) if i % 41 == 0 else Decimal(1250 + (i % 53) * 137) / 100
        if i % 17 == 0:
            net = -net
        tax = (net * Decimal("0.075")).quantize(Decimal("0.01"))
        records.append({
            "id": f"GL-{i * 3 + 10001:06d}", "date": posted.isoformat(),
            "vendor": vendors[i % len(vendors)], "description": descriptions[i % len(descriptions)],
            "account": ["5100 Supplies", "5200 Services", "5300 Freight", "5400 Maintenance"][i % 4],
            "department": ["Operations", "Administration", "Facilities", "Dispatch"][i % 4],
            "net": f"{net:.2f}", "tax": f"{tax:.2f}", "total": f"{net + tax:.2f}",
            "status": ["Paid", "Open", "On hold"][i % 3],
            "invoice": f"INV-{i // 2 + 5000}", "due": (posted + timedelta(days=30)).isoformat(),
            "method": ["Bank transfer", "Check", "Card", "Unassigned"][i % 4],
            "memo": "" if i % 9 == 0 else f"Allocation {i % 7 + 1}; retain supporting receipt for annual review.",
        })
    return records


def permit_records():
    rng = random.Random(2001)
    # Deliberately long empty interval; sparse hits must not imply a stopping rule.
    pool = list(range(20, 300)) + list(range(700, 999))
    ids = sorted([3, 7, 11, 19, 999] + rng.sample(pool, 67))
    records = []
    for i, number in enumerate(ids):
        submitted = date(2024, 2, 1) + timedelta(days=i * 3)
        pending = i % 5 == 0
        records.append({
            "reference": f"PV-{number:04d}",
            "applicant": ["Elmworks Studio", "Juniper Trading", "Riverbend Workshop", "Elmworks Studio"][i % 4],
            "type": ["Building alteration", "Shop signage", "Electrical work"][i % 3],
            "status": "Awaiting inspection" if pending else "Closed",
            "submitted": submitted.isoformat(), "fee": f"{Decimal(4500 + i * 75) / 100:.2f}",
            "address": f"{100 + i * 2} Example Avenue, Unit {i % 8 + 1}",
            "district": ["East", "West", "Central"][i % 3], "parcel": f"BLOCK-{i // 6 + 1:03d}/{i % 6 + 1:02d}",
            "contractor": "" if i % 8 == 0 else ["Fictional Build Ltd.", "Demo Electrical Co."][i % 2],
            "description": ["Replace storefront sign and repair existing mounting bracket.",
                            "Internal partition alteration; no change to building footprint.",
                            "Replace distribution panel and label all branch circuits."][i % 3],
            "inspector": "" if pending else ["Inspector A", "Inspector B"][i % 2],
            "inspection_date": "" if pending else (submitted + timedelta(days=14)).isoformat(),
            "result": "" if pending else ["Passed", "Passed with conditions"][i % 2],
            "notes": "" if pending else "Archive copy verified. Supporting documents retained on site.",
        })
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, records in (("ledgerdesk", ledger_records()), ("permitvault", permit_records())):
        path = HERE / name / f"{name}.seed.json"
        expected = json.dumps(records, indent=2, ensure_ascii=False) + "\n"
        if args.check:
            if path.read_text(encoding="utf-8") != expected:
                raise SystemExit(f"Fixture differs: {path}")
        else:
            path.write_text(expected, encoding="utf-8")
        print(f"{name}: {len(records)} records {'verified' if args.check else 'written'}")


if __name__ == "__main__":
    main()
