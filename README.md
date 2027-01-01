# ResearchMind AI V2.1

**Created by Marian Sayegh.** A personal portfolio project (© 2026 Marian Sayegh, all rights reserved; published for viewing and evaluation, not open source: see [LICENSE](LICENSE)). Third-party software keeps its own licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

A local, autonomous multi-agent academic research platform: it searches free sources, extracts claims with citations, verifies them against the evidence, debates conflicts and writes a report whose every statement is traceable. **Local models and free sources only: no paid API is reachable through the API or the dashboard** (budget is fixed at $0; the optional Anthropic pilot code is gated and off by default).

Status: working local system, not a deployed service. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) before relying on it.

## Project Demo

[![Watch the ResearchMind AI promotional film (57 seconds, narrated)](docs/images/promo-thumbnail.jpg)](https://github.com/marian98Sayegh/ResearchMind-AI/releases/tag/v2.1-demo-video)

**[▶ Watch the 57-second narrated film](https://github.com/marian98Sayegh/ResearchMind-AI/releases/tag/v2.1-demo-video)** ([direct MP4 download, 1080p, about 71 MB](https://github.com/marian98Sayegh/ResearchMind-AI/releases/download/v2.1-demo-video/ResearchMind_AI_promo_narrated.mp4)). The video is attached to a GitHub Release so the repository itself stays small.

ResearchMind AI is an autonomous research assistant built from nine cooperating AI agents: an Orchestrator that plans the work, and specialists that search free scholarly sources, read papers, verify every claim against its evidence, compare and challenge findings, and write the final report. Each finding in that report traces back to a cited source and a recorded verification verdict, and anything unsupported is flagged instead of presented as fact. Projects, evidence, verdicts and reports are kept in a persistent PostgreSQL memory, so scheduled runs pick up where the last one stopped and reuse earlier results instead of repeating work.

*The film is an original animation. Its story, characters, scenes, score and narration are illustrative and contain no real research data. Created by Marian Sayegh.*

![ResearchMind landing page](docs/images/landing.png)

| Fixture demo (synthetic data) | My projects (test account) |
|---|---|
| ![Fixture demo overview](docs/images/demo-overview.png) | ![My projects](docs/images/my-projects.png) |

## Architecture
```mermaid
%%{init: {"flowchart": {"nodeSpacing": 28, "rankSpacing": 48, "padding": 10}}}%%
flowchart TB
  subgraph CLIENTS["1 · Clients"]
    direction LR
    UI["<b>Dashboard</b><br/>React · TypeScript"]
    N8N["<b>n8n schedule</b><br/>daily, optional"]
  end

  subgraph APIS["2 · Two FastAPI processes"]
    direction LR
    ACC["<b>Accounts API</b><br/>:8767 · cookie + CSRF"]
    SCH["<b>Scheduler API</b><br/>:8765 · bearer token"]
  end

  CTL["<b>3 · Controller (orchestrator)</b><br/>the only writer<br/>approval · quotas · budget · cache"]

  subgraph PIPE["4 · Agent pipeline, one research cycle"]
    direction TB
    R["<b>Research</b><br/>search, de-duplicate"] --> A["<b>Analysis</b><br/>claims with verbatim quotes"]
    A --> V["<b>Verification</b><br/>code checks, then model"]
    V --> X["<b>Redundancy and contradiction</b><br/>bounded debate"]
    X --> S["<b>Synthesis</b><br/>structured statements"]
    S --> REP["<b>Report</b><br/>cites PASS verdicts only"]
  end

  subgraph MODELS["5 · Model routing"]
    direction TB
    ROUTE["<b>Router</b><br/>per agent · no fallback"]
    OLL["<b>Ollama</b><br/>local, $0 (default)"]
    PAID["<b>Paid provider</b><br/>off · approved · capped"]
    ROUTE --> OLL
    ROUTE -.-> PAID
  end

  subgraph DATA["6 · Sources and memory"]
    direction TB
    SRC["<b>Free sources</b><br/>OpenAlex · arXiv"]
    DB[("<b>PostgreSQL + pgvector</b><br/>projects, evidence, claims,<br/>verdicts, reports, cache")]
  end

  UI -->|"cookie"| ACC
  N8N -->|"token"| SCH
  ACC --> CTL
  SCH --> CTL
  CTL -->|"run cycle"| PIPE
  PIPE -.->|"analysis, verification,<br/>synthesis"| MODELS
  PIPE -->|"search, then commit<br/>in one transaction"| DATA

  classDef client fill:#dbeafe,stroke:#2563eb,color:#0f172a
  classDef api fill:#ede9fe,stroke:#7c3aed,color:#0f172a
  classDef core fill:#fef3c7,stroke:#d97706,color:#0f172a
  classDef agent fill:#dcfce7,stroke:#16a34a,color:#0f172a
  classDef model fill:#fce7f3,stroke:#db2777,color:#0f172a
  classDef data fill:#e0f2fe,stroke:#0369a1,color:#0f172a
  class UI,N8N client
  class ACC,SCH api
  class CTL core
  class R,A,V,X,S,REP agent
  class ROUTE,OLL,PAID model
  class DB,SRC data
  style CLIENTS fill:none,stroke:#94a3b8,stroke-dasharray:4 3
  style APIS fill:none,stroke:#94a3b8,stroke-dasharray:4 3
  style PIPE fill:none,stroke:#94a3b8,stroke-dasharray:4 3
  style MODELS fill:none,stroke:#94a3b8,stroke-dasharray:4 3
  style DATA fill:none,stroke:#94a3b8,stroke-dasharray:4 3
```
The Controller is the only component that changes state, so no endpoint, script or agent can bypass the approval, quota and budget gates. Agent roles are pure functions behind ports for sources and models; PostgreSQL is the single source of truth. Per-diagram detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Synthetic demo data and security fixtures:** [docs/DEMO_DATA.md](docs/DEMO_DATA.md)
- **Full architecture notes with diagrams and screenshots:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Accounts** (Argon2id, verified email, server-side sessions, CSRF, per-user ownership): [docs/ACCOUNTS.md](docs/ACCOUNTS.md)
- **API contract:** [docs/API.md](docs/API.md), `docs/openapi.json`; **dashboard:** [docs/DASHBOARD.md](docs/DASHBOARD.md); **n8n scheduling:** [docs/SCHEDULING.md](docs/SCHEDULING.md)
- **Design:** [SOP_V2.1.md](SOP_V2.1.md), [AGENT.md](AGENT.md), `skills/<role>/SKILL.md`, [TEST_PLAN.md](TEST_PLAN.md); migrations in `database/`.

## Quick start

Follow the steps in order. Commands run from the project folder unless a step says otherwise. More detail: [docs/INSTALL.md](docs/INSTALL.md).

### Before you begin

- **Terminal.** Windows: PowerShell (Windows Terminal recommended). Linux and macOS: any shell such as bash or zsh. From step 5 on you need **three terminal windows open at the same time**.
- **Required tools.** Git, Python 3.13, Node.js 22 or newer (with npm), and Docker with Compose v2. Docker Desktop must be running on Windows and macOS. Docker only hosts the PostgreSQL database.
- **Optional: Ollama.** Needed only to run real research; you can register, browse and try the demo without it (step 4).

### 1. Check your tools

Windows (PowerShell):

```powershell
python --version
node --version
docker compose version
```

Linux and macOS:

```bash
python3 --version
node --version
docker compose version
```

Python must report 3.13.x and Node 22 or newer. If `python` is a different version on Windows, use `py -3.13` in its place in step 3.

### 2. Get the code

```bash
git clone https://github.com/marian98Sayegh/ResearchMind-AI.git
cd ResearchMind-AI
```

### 3. Install everything

One command creates the virtual environment, installs the pinned Python and npm dependencies, writes a `.env` file with a freshly generated database password, starts PostgreSQL in Docker (port 5433) and creates the database. It never overwrites an existing `.env` and is safe to run again.

Windows (PowerShell):

```powershell
python scripts\bootstrap.py --start-db
```

Linux and macOS:

```bash
python3 scripts/bootstrap.py --start-db
```

### 4. Optional: install Ollama for real research runs

1. Install Ollama from <https://ollama.com/download> and make sure it is running. It listens on `http://127.0.0.1:11434`.
2. Download the default model (about 4.7 GB):

```bash
ollama pull qwen2.5:7b
```

3. Check that it is installed:

```bash
ollama list
```

To use another address or model, add `RM_OLLAMA_URL=...` or `RM_LOCAL_MODEL=...` to `.env`. Research uses local models and free sources only; see [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

### 5. Start the API (terminal 1)

Windows (PowerShell):

```powershell
.venv\Scripts\python.exe scripts\serve_api.py --role accounts
```

Linux and macOS:

```bash
.venv/bin/python scripts/serve_api.py --role accounts
```

Leave this window open. The API listens on `127.0.0.1:8767`.

### 6. Start the dashboard (terminal 2)

Open a second terminal in the project folder.

```bash
cd frontend
npm run dev
```

The same two commands work in PowerShell, bash and zsh. Leave it open. Use `http://localhost:5173` in your browser (not `127.0.0.1`).

### 7. Register and confirm your email address (terminal 3)

1. Open <http://localhost:5173/#/register> and create an account.
2. In a third terminal in the project folder, print the verification message. In this local test mode no email is sent; the message is written to a local folder.

Windows (PowerShell):

```powershell
.venv\Scripts\python.exe scripts\dev_mailbox.py
```

Linux and macOS:

```bash
.venv/bin/python scripts/dev_mailbox.py
```

3. Open the link it prints, then sign in.

### 8. Optional: try the labeled demo (no Ollama needed)

The fixture demo uses synthetic data, no network and costs nothing. Run these once, then keep the last command running and follow [docs/DASHBOARD.md](docs/DASHBOARD.md) to open it.

Windows (PowerShell):

```powershell
.venv\Scripts\python.exe scripts\setup_dev_db.py --demo
.venv\Scripts\python.exe scripts\seed_demo.py
.venv\Scripts\python.exe scripts\serve_demo.py
```

Linux and macOS:

```bash
.venv/bin/python scripts/setup_dev_db.py --demo
.venv/bin/python scripts/seed_demo.py
.venv/bin/python scripts/serve_demo.py
```

### Stopping and troubleshooting

- Stop the API and dashboard with Ctrl+C in their windows. Stop the database with `docker compose stop db`; start it again with `docker compose up -d db`.
- `Port 5173 is already in use`: close whatever else is using it; the dashboard needs that exact port.
- Database connection errors: make sure Docker is running, then repeat step 3.
- Run the test suites: see [Tests and CI](#tests-and-ci).

## Tests and CI
`pytest` (unit + PostgreSQL integration), `cd frontend && npm run ci` (types, vitest, build), `npm run e2e` (Playwright: register, verify, log in, create a project, log out). GitHub Actions (`.github/workflows/ci.yml`) runs all of them plus `pip-audit`, `npm audit` and a gitleaks scan.

## Safety rules the code enforces
No secrets in the repository (`.env`, `.secrets/` are git-ignored; a test fails if a live secret is tracked) · project data visible only to its owner · scheduler tokens act for one project only · every state-changing call is idempotent · a report can only cite a PASS verification · nothing is sent by email in local test mode, and the UI says so.

## Copyright
© 2026 Marian Sayegh. All rights reserved. The notice in [LICENSE](LICENSE) covers only the original material in this repository (code, documentation, diagrams, screenshots, synthetic demo data). Third-party dependencies are listed with their licenses in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); none of their source code is included here.
