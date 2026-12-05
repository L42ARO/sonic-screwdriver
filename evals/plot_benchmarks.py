"""Render README benchmark charts from a committed aggregate snapshot, not live data.

python -m pip install -r evals/requirements-plots.txt
python evals/plot_benchmarks.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter, MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "evals/benchmarks/latest.json"
if not SOURCE.exists():
    SOURCE = ROOT / "evals/benchmarks/2026-11-30-baseline.json"
OUTPUT = ROOT / ".github/benchmarks"
PREVIEW = ROOT / "evals/results/benchmark-preview"
NAMES = {"dentasoft": "DentaSoft", "stockpilot": "StockPilot", "ledgerdesk": "LedgerDesk", "permitvault": "PermitVault"}


def duration(seconds):
    minutes, remainder = divmod(round(seconds), 60)
    return f"{minutes}m {remainder:02d}s" if minutes else f"{remainder}s"


def render(snapshot, mode):
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.fonttype": "none", "svg.hashsalt": "sonic-benchmark"})
    historical = "before" in snapshot["phase"].lower()
    cases = [r for r in snapshot["cases"] if r["mode"] == mode]
    title = "Batch requests" if mode == "batch" else "Migrations"
    metric = "Correct records / 5 requested (%)" if mode == "batch" else "Correct records / source fixture (%)"
    fig, (coverage, throughput) = plt.subplots(1, 2, figsize=(13.4, 6.1),
        gridspec_kw={"width_ratios": [1.35, 1]}, sharey=True)
    fig.patch.set_facecolor("#f8fafc")
    fig.subplots_adjust(left=0.115, right=0.96, top=0.75, bottom=0.22, wspace=0.30)
    fig.text(0.025, 0.95, title, fontsize=23, weight="bold", color="#0f172a")
    caption = ("HISTORICAL BASELINE / BEFORE PARTIAL-DELIVERY FIX" if historical else "POST-FIX DESKTOP RERUN")
    fig.text(0.025, 0.89, f"{caption} / {snapshot['date']}",
             fontsize=10, weight="bold", color="#9a3412")
    fig.text(0.025, 0.84, f"Python client · {snapshot['model']} · {snapshot['reasoning']} reasoning · one run per app · synthetic records",
             fontsize=10.5, color="#475569")
    positions = list(range(len(cases)))
    denominators = [r["requested_records"] if mode == "batch" else r["expected_records"] for r in cases]
    captured = [100 * r["correct_captured_unique_records"] / n for r, n in zip(cases, denominators)]
    delivered = [100 * r["correct_delivered_unique_records"] / n for r, n in zip(cases, denominators)]
    coverage.barh([y - 0.16 for y in positions], captured, height=0.27, color="#94a3b8", label="Captured, fixture-verified")
    bars = coverage.barh([y + 0.16 for y in positions], delivered, height=0.27, color="#0f766e", label="Delivered by SDK")
    coverage.bar_label(bars, labels=[f"{p:.1f}%" if p % 1 else f"{p:.0f}%" for p in delivered],
                       padding=5, fontsize=10, color="#115e59", weight="bold")
    coverage.set_xlim(0, 119)
    coverage.set_xticks([0, 25, 50, 75, 100])
    coverage.xaxis.set_major_formatter(PercentFormatter())
    coverage.set_yticks(positions, [NAMES[r["program"]] for r in cases])
    coverage.set_xlabel(metric, fontsize=10)
    coverage.legend(loc="lower left", bbox_to_anchor=(-0.02, 1.02), ncol=2, frameon=False, fontsize=9)
    rates = [60 * r["correct_delivered_unique_records"] / r["seconds"] for r in cases]
    maximum = max(rates) or 1
    throughput.barh(positions, rates, height=0.44, color="#2563eb")
    throughput.set_xlim(0, maximum * 1.78)
    throughput.set_xlabel("Correct delivered records per minute", fontsize=10)
    throughput.xaxis.set_major_locator(MaxNLocator(4))
    throughput.tick_params(axis="y", left=False, labelleft=False)
    for y, r, n, rate in zip(positions, cases, denominators, rates):
        if r.get("evaluation_interrupted"):
            status = "harness interrupted"
        elif r.get("false_completion"):
            status = "false completion"
        elif r["status"] == "incomplete":
            status = "stopped early"
        elif r["correct_delivered_unique_records"] < n:
            status = "underfilled"
        else:
            status = "fulfilled" if mode == "batch" else "complete"
        throughput.text(rate + maximum * .04, y - .03, f"{rate:.2f} / min", fontsize=10,
                        color="#1e40af", weight="bold", va="center")
        throughput.text(0, y + .40,
            f"{r['correct_delivered_unique_records']}/{n} correct · {duration(r['seconds'])} · {status}",
            fontsize=8.8, color="#64748b", va="center")
    for ax in (coverage, throughput):
        ax.set_facecolor("#f8fafc")
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e2e8f0", linewidth=.8)
        ax.tick_params(colors="#475569", labelsize=9, length=0, pad=8)
        for spine in ax.spines.values():
            spine.set_visible(False)
    coverage.set_ylim(len(cases) - .35, -.65)
    fig.text(.025, .105, "Correct records require every requested field to match. Missing records reduce coverage; partial failures remain visible.",
             fontsize=9, color="#475569")
    note = ("Five records requested per batch; underfilled and failed requests remain visible."
            if mode == "batch" else ("Migration budget: 600s between jobs." if historical else "No ten-minute migration cutoff; individual job limits apply.") + " PermitVault: PV-0000…PV-0999.")
    fig.text(.025, .065, note, fontsize=9, color="#475569")
    fig.text(.025, .025, "These measure the model/UI workflow, not relative SDK speed. Agent completion claims are checked against the entire fixture.",
             fontsize=8.6, color="#64748b")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    PREVIEW.mkdir(parents=True, exist_ok=True)
    metadata = {"Title": f"{title}: extraction benchmark {snapshot['date']}", "Description": metric,
                "Date": None, "Creator": "sonic-screwdriver benchmark plotter"}
    fig.savefig(OUTPUT / f"{mode}-performance.svg", metadata=metadata)
    svg = OUTPUT / f"{mode}-performance.svg"
    svg.write_text("\n".join(line.rstrip() for line in svg.read_text(encoding="utf-8").splitlines()) + "\n", encoding="utf-8")
    fig.savefig(PREVIEW / f"{mode}-performance.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.fonttype": "none", "svg.hashsalt": "sonic-benchmark-2026-11-30"})
    snapshot = json.loads(SOURCE.read_text(encoding="utf-8"))
    for mode in ("batch", "migration"):
        render(snapshot, mode)
        print(OUTPUT / f"{mode}-performance.svg")
