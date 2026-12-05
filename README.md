<p align="center">
  <img src=".github/banner/sonic-screwdriver-banner.png" alt="sonic-screwdriver: an API for software that has no API" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-22c55e?style=flat-square" alt="License: AGPL-3.0"></a>
  <a href="sdk"><img src="https://img.shields.io/badge/SDKs-MPL--2.0-22c55e?style=flat-square" alt="SDKs: MPL-2.0"></a>
  <img src="https://img.shields.io/badge/status-prototype-f59e0b?style=flat-square" alt="Status: prototype">
  <a href="https://app.sonicscrew.click"><img src="https://img.shields.io/badge/hosted-app.sonicscrew.click-22c55e?style=flat-square" alt="Hosted at app.sonicscrew.click"></a>
  <a href="https://github.com/L42ARO/sonic-screwdriver/stargazers"><img src="https://img.shields.io/github/stars/L42ARO/sonic-screwdriver?style=flat-square&color=22c55e" alt="GitHub stars"></a>
  <a href="https://github.com/L42ARO/sonic-screwdriver/commits/main"><img src="https://img.shields.io/github/last-commit/L42ARO/sonic-screwdriver?style=flat-square" alt="Last commit"></a>
</p>

<p align="center">
  <a href="compute-box"><img src="https://img.shields.io/badge/Go-00ADD8?style=for-the-badge&logo=go&logoColor=white" alt="Go"></a>
  <a href="local-agent"><img src="https://img.shields.io/badge/Rust-000000?style=for-the-badge&logo=rust&logoColor=white" alt="Rust"></a>
  <a href="sdk/python"><img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python"></a>
  <a href="sdk/typescript"><img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript"></a>
  <img src="https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/OpenAI-412991?style=for-the-badge&logo=openai&logoColor=white" alt="OpenAI">
  <img src="https://img.shields.io/badge/Windows-0078D4?style=for-the-badge&logo=windows&logoColor=white" alt="Windows">
</p>

<p align="center">
  <a href="https://sonicscrew.click/docs/"><b>Docs</b></a> ·
  <a href="https://app.sonicscrew.click"><b>Try it hosted</b></a> ·
  <a href="https://sonicscrew.click/docs/self-hosting/">Self-host</a> ·
  <a href="sdk">SDKs</a> ·
  <a href="#license">License</a>
</p>

---

**sonic-screwdriver turns a desktop program that has no API into one you can call from
code, to integrate with it or migrate data out.** You describe a task as a typed
function, such as "look up patient P-1004". An AI
agent then carries it out on the real program, the way a person would: it looks at the
screen and uses the mouse and keyboard.

It doesn't use accessibility trees, database access or other shortcuts. That's the point:
it's made for the 1998 records program, the vendor tool with no export, the app only a
human at the front desk can drive.

```sh
pip install sonicscrew        # or: npm install sonicscrew zod  ·  go get github.com/L42ARO/sonic-screwdriver/sdk/go
```

```python
from pydantic import BaseModel
from sonic_screwdriver import Sonic

clinic = Sonic(project="dental-clinic", machine="front-desk")

class Patient(BaseModel):
    found: bool
    first_name: str | None = None
    phone: str | None = None

@clinic.operation
async def lookup_patient(patient_id: str) -> Patient:
    """Find a patient in DentaSoft by Patient ID and read their record."""

await clinic.sync()                         # once, at startup
patient = await lookup_patient("P-1004")    # an agent does it on the clinic's PC
```

The signature is the input and the return type is the output. The docstring tells the
agent what to do. The function body never runs. The same works in
[TypeScript](sdk/typescript) (Zod schemas) and [Go](sdk/go) (structs).

**[Read the docs →](https://sonicscrew.click/docs/)** Getting started, writing operations,
the agent, self-hosting, and security.

## How it works

```
 your backend (Python / TypeScript / Go SDK)
        │  HTTPS: sync operations, run one, progress streamed (SSE)
        ▼
 compute-box (Go) ───────── OpenAI (the brain: decides every click)
        │  WebSocket, opened outbound by the agent (no inbound ports)
        ▼
 SonicScrew Local Agent (Rust) on the Windows PC
        │  screenshots in, mouse and keyboard out
        ▼
 the legacy program
```

| Piece | Role |
|---|---|
| **[compute-box](compute-box)** | The server. It holds projects, operations, machines and API keys, runs the model loop, and has a web dashboard with jobs, step-by-step screenshots, a playground and spend tracking. It runs on SQLite, in a single Docker container. |
| **[local-agent](local-agent)** | The hands and eyes: a small Windows tray app that takes screenshots and clicks and types exactly as told. It has no AI of its own. It connects outward with a per-machine token and updates itself with signed releases. |
| **[sdk](sdk)** | Python, TypeScript and Go clients: operations as typed functions, input and output validation, streamed progress, stable error codes. |
| **[test-target](test-target)** | Fake legacy apps to practise on: DentaSoft (dental records), StockPilot (inventory), LedgerDesk (a wide accounting register) and PermitVault (an exact-reference permit archive). |
| **[test-source](test-source)** | Sample clinic backends in all three languages that call DentaSoft through the SDKs. |
| **[evals](evals)** | Repeatable end-to-end runs that measure success rate, time and cost. |

## Features

- **Vision only.** It works with any Windows program, however old, with no integration
  on the program's side.
- **Typed operations.** Inputs and outputs are validated on both ends, and results come
  back as structured data, not text.
- **Batch retrieval and resumable extraction (prototype).** Python, TypeScript and Go
  operations returning arrays/slices can retrieve bounded batches or carry a guide, scratchpad and conversation
  across migration jobs. Your SDK code saves results and acknowledges delivery. See
  the [Python](sdk/python/#batch-retrieval-and-resumable-migration),
  [TypeScript](sdk/typescript/#batch-retrieval-and-migrations) and
  [Go](sdk/go/#batch-retrieval-and-migrations) SDKs. Extraction quality and
  coverage are measured against the [synthetic targets](evals/#batch-and-migration-extraction).
- **Programs and machines.** A project names the programs it uses, and each machine says
  where they're installed. The agent opens, finds and focuses windows as needed.
- **Safe by default.**
  - Machine tokens work only for their own machine and can be revoked one at a time.
  - Each user has a model spend cap.
  - An on-screen "agent at work" overlay shows while a job runs.
- **Observable.** Every job keeps its steps, screenshots, tokens and cost, and you can
  watch them live in the dashboard.
- **Self-updating agent.** Agent updates are signed with the project's release key. The
  agent asks before installing one and waits until no job is running.

## Extraction performance

Latest desktop rerun: **2026-12-02**, Python client, `gpt-6-luna`, low reasoning, one run per app and mode.
These measure model/UI extraction, not relative SDK speed. Migration had no ten-minute cutoff; individual job limits still applied. Incomplete runs and incorrect completion claims remain visible.

**Harness interruption:** a Windows status-file sharing violation stopped the evaluator during PermitVault migration. Its saved destination is scored as incomplete; this is not a completed migration or a model-only failure. No desktop work was rerun during offline recovery.

![Batch retrieval: correct unique records out of five requested, and throughput.](.github/benchmarks/batch-performance.svg)

![Migration: correct unique records out of the entire source, and throughput.](.github/benchmarks/migration-performance.svg)

| Program | Mode | Delivered / source | Correct entire records | Fields / retrieved | Outcome |
|---|---|---:|---:|---:|---|
| dentasoft | batch | 3 / 12 | 3 | 100.00% | Underfilled |
| stockpilot | batch | 5 / 46 | 5 | 100.00% | completed |
| ledgerdesk | batch | 5 / 384 | 5 | 100.00% | completed |
| permitvault | batch | 2 / 72 | 2 | 100.00% | Underfilled |
| dentasoft | migration | 12 / 12 | 11 | 99.31% | incomplete |
| stockpilot | migration | 31 / 46 | 31 | 100.00% | Incorrect completion claim |
| ledgerdesk | migration | 39 / 384 | 39 | 100.00% | incomplete |
| permitvault | migration | 3 / 72 | 3 | 100.00% | Harness interrupted |

Batch requests asked for **five records**; their source coverage is not a request for full migration. Correct-record chart counts require every requested field to match. Field accuracy on retrieved records excludes missing records; the snapshot also reports full-source field accuracy, including missing records.

A migration is reported complete only when the agent declares exhaustion and all source identities are present. The agent's `done` claim alone does not prove completeness. PermitVault covers the bounded range `PV-0000` through `PV-0999`, not an unknown archive.

Captured drafts and caller-owned destinations were checked against the synthetic fixtures. Destination writes precede acknowledgment. These results establish current limitations; full migration reliability is still under development.

See the [latest aggregate snapshot](evals/benchmarks/latest.json), [historical baseline](evals/benchmarks/2026-11-30-baseline.json), and [methodology](evals/benchmarks/README.md).

## Quick start

1. Sign in at **[app.sonicscrew.click](https://app.sonicscrew.click)** with GitHub and
   follow the checklist on the Overview page.
2. Install the **SonicScrew Local Agent** from the
   [latest release](https://github.com/L42ARO/sonic-screwdriver/releases/latest) on a
   Windows computer.
3. Run the demo in the **Playground**, then call it from your code.

The [Getting started guide](https://sonicscrew.click/docs/) walks through each step, and
[Self-hosting](https://sonicscrew.click/docs/self-hosting/) covers running your own server
with Docker.

## Develop from source

To work on sonic-screwdriver itself you need Windows, Go, Rust and Python 3, plus an
OpenAI key (or `SONIC_BRAIN=scripted` to test without a model).

```powershell
# 1. compute-box. In compute-box/.env set OPENAI_KEY=... and SONIC_OWNER_PASSWORD=...
cd compute-box; go run .              # http://localhost:8080

# 2. The agent: URL http://localhost:8080, machine name demo-machine, and its token
cd local-agent; cargo build --release; .\target\release\SonicScrew-Local-Agent.exe

# 3. A sample backend, which registers the project, the machine and DentaSoft
cd test-source\python-clinic-backend
$env:SONIC_URL = "http://localhost:8080"; $env:SONIC_API_KEY = "sonic_sk_..."
$env:DENTASOFT_SCRIPT = "$PWD\..\..\test-target\dentasoft\dentasoft.py"
.\.venv\Scripts\uvicorn main:app
```

The docs site is in [`docs/`](docs) (Starlight): `cd docs; npm install; npm run dev`.

<details>
<summary><b>Where everything is</b></summary>

| Path | What it is |
|---|---|
| `docs/` | The documentation site at sonicscrew.click/docs (Starlight, Markdown pages) |
| `compute-box/` | Go server: caller API, agent hub, job queues, OpenAI brain, budgets, dashboard |
| `compute-box/README.md` | Settings, API, how a job runs, caching and cost, Docker |
| `local-agent/` | Rust agent: screen, mouse and keyboard; tray app; updates |
| `local-agent/README.md` | Action list, CLI, overlay, coordinates, updates |
| `sdk/python/`, `sdk/typescript/`, `sdk/go/` | The SDKs |
| `test-source/*-clinic-backend/` | The same clinic backend in Python (FastAPI), TypeScript (Express + Zod) and Go |
| `test-target/dentasoft/` | DentaSoft, a fake 1998 dental records program (Tkinter, deliberately laggy) |
| `test-target/stockpilot/` | StockPilot, a fake inventory program |
| `test-target/ledgerdesk/` | LedgerDesk, a dense accounting register with two-axis scrolling and detail tabs |
| `test-target/permitvault/` | PermitVault, a sparse permit archive searched one exact reference at a time |
| `evals/` | End-to-end evaluation suites: `python evals/run.py dentasoft --cold-start` |

</details>

## Design decisions

- **Vision only.** The agent never reads UI Automation or accessibility trees, so it
  handles anything a person can see.
- **Windows first.** Each machine has one agent. A person can watch, and pause the agent
  from the tray.
- **The model sits behind our own tools.** The agent's actions are our own tool
  definitions, so the agent stays the same whatever model drives it. OpenAI is the
  provider today.
- **Operations live in your code.** They're declared next to the code that calls them
  and synced per project, and every run streams its progress over Server-Sent Events.

## Roadmap

- [x] Vision agent that drives any Windows program with screenshots, mouse and keyboard
- [x] Typed operations from Python, TypeScript and Go SDKs
- [x] Dashboard with jobs, step-by-step screenshots, playground and spend tracking
- [x] Per-machine tokens, per-user spend caps and Docker self-hosting
- [x] Hosted service at [app.sonicscrew.click](https://app.sonicscrew.click)
- [x] Signed, in-place updates for the agent
- [ ] A stop button or hotkey on the agent, so a person can halt a job at any moment
- [ ] The agent on macOS and Linux, not only Windows
- [ ] More AI providers besides OpenAI, such as Claude and Kimi
- [ ] SDKs for more languages besides Python, TypeScript and Go, such as C#, Java and Rust
- [ ] An MCP server, so developers can set up projects, machines and operations from their AI coding tools
- [x] Python, TypeScript and Go batch retrieval and resumable extraction with destination acknowledgments
- [ ] Improve migration coverage and speed across all four synthetic targets
- [ ] Batch inserts into legacy applications
- [ ] Recording and replaying click paths, to cut the time and cost of repeated operations
- [ ] A generated OpenAPI spec and a `sonic` CLI

## License

- The compute-box, local-agent, examples, test targets and evals are under the
  [GNU Affero General Public License v3.0](LICENSE). If you distribute modified versions,
  or let others use them over a network (for example as a hosted service), you must
  publish your changes under the same license.
- The SDKs in [`sdk/`](sdk) are under the [Mozilla Public License 2.0](sdk/go/LICENSE).
  Changes to the SDK files themselves must be shared. Applications that use the SDKs can
  be under any license, including proprietary.
