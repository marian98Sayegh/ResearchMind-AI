<div align="center">

<img src="docs/assets/brand/banner.png" alt="ResearchMind AI V2.1: nine agents, every claim verified against its evidence" width="100%">

**An autonomous multi-agent research platform where every statement in the report traces back to a verified source.**

Created by **Marian Sayegh**

![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)
![Ollama](https://img.shields.io/badge/Local%20models-Ollama-000000)

[Demo](#product-demo) · [How it works](#how-it-works) · [Architecture](#system-architecture) · [Features](#key-engineering-features) · [Security](#security-and-reliability) · [Installation](#installation-and-quick-start) · [Documentation](#documentation-and-project-ownership)

</div>

> **Status:** a working local application. It runs on local models and free sources only (budget fixed at $0). The repository also contains an optional configuration for hosting a read-only, synthetic-data public demo on free tiers ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)); live research is switched off in that mode. Read [Limitations and deployment](#limitations-and-deployment) before relying on it.

---

## Product demo

[![Watch the ResearchMind AI promotional film (57 seconds, narrated)](docs/images/promo-thumbnail.jpg)](https://github.com/marian98Sayegh/ResearchMind-AI/releases/tag/v2.1-demo-video)

**[▶ Watch the 57-second narrated film](https://github.com/marian98Sayegh/ResearchMind-AI/releases/tag/v2.1-demo-video)** ([direct MP4 download, 1080p, about 71 MB](https://github.com/marian98Sayegh/ResearchMind-AI/releases/download/v2.1-demo-video/ResearchMind_AI_promo_narrated.mp4)). The video is attached to a GitHub Release so the repository stays small. It is an original animation: its story, characters, score and narration are illustrative and contain no real research data. It shows a stylised agent lineup; the product's actual nine agents are listed [below](#the-nine-agents).

### The product, as it runs

Every screenshot below is a real capture of the dashboard running the bundled **fixture demo**: synthetic data (a fictional "SyntheticMath" benchmark), no network, no model, no cost. It is labelled as synthetic inside the app. See [docs/DEMO_DATA.md](docs/DEMO_DATA.md).

| | |
|---|---|
| ![Project overview with target progress, claim counts and the research pipeline](docs/assets/screenshots/overview.png) | ![Live research lab: each agent at its desk with its task count](docs/assets/screenshots/live-lab.png) |
| **Overview.** Progress toward the approved target, verified claims, token use, and the pipeline stage by stage. | **Live lab.** Each agent at its station, showing what the server recorded for it. |
| ![Report findings, each with its author wording, quantities and uncertainty](docs/assets/screenshots/report-findings.png) | ![Agent roster page](docs/assets/screenshots/agents.png) |
| **Report.** Findings carry numbered citations, the reported quantities and an explicit uncertainty note. Conflicting findings are kept side by side, not merged. | **Agents.** The roster, one job per agent, in the product's own words. |

<details>
<summary>More screens: plan, activity, contradictions, metrics, models</summary>

| | |
|---|---|
| ![Plan](docs/assets/screenshots/plan.png) | ![Runs and activity](docs/assets/screenshots/runs-activity.png) |
| ![Contradictions](docs/assets/screenshots/contradictions.png) | ![Metrics](docs/assets/screenshots/metrics.png) |
| ![Models and budget](docs/assets/screenshots/models.png) | ![How it works page](docs/assets/screenshots/how-it-works.png) |

</details>

---

## The problem and the solution

**The problem.** Language models write fluent summaries whether or not the sources support them. In research, a confident sentence with an invented number or a quote that is not in the paper is worse than no sentence at all, and a one-shot chat gives you no way to see which statement rests on which source.

**The approach.** ResearchMind splits the work across specialised agents and puts the guarantees in code and in the database, not in prompts:

- a claim must carry a **verbatim quote**, and code checks that the quote really occurs in the stored evidence;
- every claim gets a recorded **verdict** (PASS, FAIL, INSUFFICIENT_EVIDENCE or NEEDS_REVIEW);
- the report is **rendered by code** and can cite only PASS verdicts; the database itself rejects any other citation;
- conflicting findings are **flagged and kept side by side** for human review, never silently resolved;
- everything is stored in PostgreSQL, so a run that stops resumes from its last checkpoint and unchanged papers are served from cache instead of being re-analysed.

---

## How it works

### The nine agents

The **Controller** is the orchestrator: it enforces approval, quotas and budget and is the only component allowed to write state. The nine agents are pure functions that the Controller calls.

| Agent | Role | What it does |
|---|---|---|
| **Scout** | Research | Searches the free sources named in the approved plan, removes duplicates and queues candidate papers within the daily cap. |
| **Reader** | Analysis | Reads each accepted paper (titles and abstracts today) and extracts claims, each with a verbatim quote. |
| **Verifier** | Verification | Checks every claim against its evidence: the quote must occur, numbers must match, then a model judges support. |
| **Matcher** | Redundancy | Groups claims from different papers that say the same thing, so repeated wording is not counted as independent replication. |
| **Contrast** | Contradiction | Flags candidate contradictions between verified claims for human review. |
| **Critic** | Critique | Challenges weak, over-general or unsupported claims before they reach the report. |
| **Author** | Synthesis | Writes structured statements, each naming the claim ids it rests on. |
| **Assessor** | Evaluation | Evaluates the run. |
| **Tuner** | Optimization | Proposes improvements; proposals need human approval. |

### From request to verified report

1. **Request.** The owner states the question, scope, target, daily cap and a $0 budget, and approves the plan. Nothing runs before approval.
2. **Eligibility.** The Controller checks the approved plan, remaining quota and that no run is already open.
3. **Research and reading.** Scout finds and de-duplicates papers; Reader extracts claims with quotes.
4. **Verification.** Code checks first, then a model verdict per claim.
5. **Comparison.** Matcher groups repeats; Contrast flags disagreements, which go to a bounded debate and then human review.
6. **Challenge and synthesis.** Critic challenges weak claims; Author writes statements that name their claim ids.
7. **Report and commit.** The report is rendered by code from PASS verdicts only, and results, cache and usage commit in one transaction.

<details>
<summary>Diagram: the nine-agent workflow</summary>

<img src="docs/assets/diagrams/workflow.png" alt="Workflow from research request through eligibility, Scout, Reader, Verifier, Matcher and Contrast, bounded debate, Critic, Author, report, Assessor and Tuner, to commit" width="340">

Editable source: [workflow.mmd](docs/assets/diagrams/workflow.mmd)

</details>

### Evidence tracing and verification verdicts

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 28, "rankSpacing": 40, "padding": 10}}}%%
flowchart TB
  EV["<b>Evidence</b><br/>title and abstract, append-only"] --> CL["<b>Claim</b><br/>verbatim quote + reported numbers"]
  CL --> CK{"<b>Code checks</b><br/>quote in evidence?<br/>numbers match?"}
  CK -->|"no"| REJ["<b>Rejected</b><br/>never shown as a finding"]
  CK -->|"yes"| VD["<b>Verdict</b><br/>PASS · FAIL<br/>INSUFFICIENT_EVIDENCE<br/>NEEDS_REVIEW"]
  VD -->|"FAIL, INSUFFICIENT<br/>or NEEDS_REVIEW"| HELD["<b>Held back</b><br/>counted and disclosed,<br/>not cited"]
  VD -->|"PASS"| SYN["<b>Synthesis</b><br/>statements name claim ids"]
  SYN --> DBR{"<b>Database rule</b><br/>citation must reference<br/>a PASS verification"}
  DBR --> REP["<b>Report</b><br/>rendered by code,<br/>with disclosures"]

  classDef ev fill:#e0f2fe,stroke:#0369a1,color:#0f172a
  classDef gate fill:#fef3c7,stroke:#d97706,color:#0f172a
  classDef ok fill:#dcfce7,stroke:#16a34a,color:#0f172a
  classDef bad fill:#fee2e2,stroke:#dc2626,color:#0f172a
  class EV,CL ev
  class CK,DBR gate
  class VD,SYN,REP ok
  class REJ,HELD bad
```

---

## System architecture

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

The Controller is the only component that changes state, so no endpoint, script or agent can bypass the approval, quota and budget gates. Agent roles are pure functions behind two ports (sources and models); PostgreSQL is the single source of truth. Accounts and scheduling run as two separate FastAPI processes with different credentials.

<details>
<summary>Alternative view: layers, ports and adapters (image)</summary>

<img src="docs/assets/diagrams/architecture.png" alt="Layered architecture: clients, two FastAPI processes, Controller, nine agents, ports and adapters, PostgreSQL" width="480">

Editable source: [architecture.mmd](docs/assets/diagrams/architecture.mmd). More diagrams and notes: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

</details>

---

## Key engineering features

| Area | What is implemented |
|---|---|
| **Multi-agent orchestration** | A single Controller owns all writes. Agents are pure functions behind `SourceAdapter` and `ModelProvider` ports, so sources and models are swappable and testable with fixtures. One open run per project, leases and bounded retries. |
| **Evidence verification** | Verbatim-quote and number checks in code before any model verdict; four verdicts; the report can cite PASS only, enforced by a composite foreign key in PostgreSQL. |
| **Persistent research memory** | PostgreSQL 16 with pgvector holds projects, evidence, claims, verdicts, reports, cache and usage. Evidence is append-only. An interrupted run resumes from its checkpoint; unchanged papers are reused from cache. |
| **Accounts and ownership** | Registration with verified email, Argon2id password hashing, server-side sessions, per-user ownership: another user's project answers 404. |
| **API design** | FastAPI with a committed OpenAPI contract (`docs/openapi.json`) checked in CI, generated TypeScript types for the dashboard, idempotency keys on state-changing calls. |
| **Scheduling** | Optional daily run through n8n, calling a scheduler API with a project-scoped bearer token. The workflow ships disabled as a template. |
| **Model routing** | Per-agent routing to local Ollama (default, $0). A paid provider is gated, off by default and never used as an automatic fallback. |
| **Automated testing** | Python unit and PostgreSQL integration suites, frontend unit tests, Playwright end-to-end tests, and security regression tests. See [Testing and CI](#testing-and-ci). |

---

## Technology stack

| Responsibility | Technology |
|---|---|
| Backend and APIs | Python 3.13, FastAPI, Uvicorn, Pydantic v2 |
| Persistence | PostgreSQL 16 with pgvector via psycopg 3; forward-only SQL migrations (`database/001` to `009`); Docker Compose for the database |
| Authentication | argon2-cffi (Argon2id), server-side sessions |
| Email | Local file mailbox (default, simulated), SMTP, or Brevo's HTTPS transactional API (optional) |
| Local models | Ollama (default `qwen2.5:7b`); optional, gated Anthropic SDK code for an approved pilot, off by default |
| Free sources | OpenAlex, arXiv |
| Frontend | React 18, TypeScript, Vite 7 |
| Testing | pytest, Vitest, Playwright |
| Automation and CI | GitHub Actions, n8n (optional scheduler), pip-audit, npm audit, gitleaks |

---

## Security and reliability

These are the mechanisms the code implements; nothing here is a guarantee beyond them. Details in [docs/ACCOUNTS.md](docs/ACCOUNTS.md).

- **Ownership isolation.** Project data is visible only to its owner; access to another user's project returns 404.
- **Sessions and CSRF.** Server-side sessions (only a hash of the session id is stored), HttpOnly cookie, idle and absolute expiry. Cookie-authenticated writes require a CSRF token and an allowed `Origin`.
- **Passwords and abuse limits.** Argon2id with per-hash salt, length and common-password checks, per-IP and per-account login throttling.
- **Two API roles.** The browser API accepts cookies only; the scheduler API accepts a project-scoped token only. Tokens cannot act on other projects.
- **Idempotency.** Every state-changing call is idempotent, so retries do not duplicate runs.
- **Budget and cost control.** The budget is fixed at $0 on local models; a paid model needs its own explicit approval and cap, and is never a fallback.
- **Secret handling.** No secrets in the repository; `.env` and `.secrets/` are git-ignored, and a test fails if a live secret is tracked. CI runs a gitleaks scan.
- **Public-demo isolation.** In the optional `public_demo` mode the controller refuses to start any run, the server refuses to start if it holds provider keys or bearer/admin tokens, anonymous visitors can only read the synthetic demo project, and registration has daily and per-address ceilings.
- **Honest UI.** Nothing is emailed in local test mode and the UI says so; demo data is labelled synthetic; prompt-injection text inside papers is treated as data.

---

## Testing and CI

| Suite | Command | Covers |
|---|---|---|
| Python unit and integration | `pytest` | contracts, security, accounts, controller, pipeline, API, migrations (integration runs against PostgreSQL) |
| Frontend | `cd frontend && npm run ci` | type-check, Vitest, production build |
| End-to-end | `cd frontend && npm run e2e` | Playwright: register, verify, log in, create a project, log out |

GitHub Actions ([ci.yml](.github/workflows/ci.yml)) runs the Python unit and integration jobs, the frontend job, the Playwright job, `pip-audit` and `npm audit`, and a gitleaks secret scan, and checks that the committed OpenAPI contract and generated frontend types are current. Two integration tests need a private labelled benchmark that is not in this repository and are skipped here. Current results are on the repository's Actions tab; none are quoted in this README.

---

## Installation and Quick Start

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
- Run the test suites: see [Testing and CI](#testing-and-ci).

---

## Limitations and deployment

ResearchMind is a **working local application**. It includes an optional, read-only public-demo configuration, but this repository does not operate a hosted service. Summary of [docs/LIMITATIONS.md](docs/LIMITATIONS.md):

- Analysis uses titles and abstracts; full-text analysis is not built. Verification quality has no reported accuracy figure yet: the labelled benchmark is too small.
- Local models and free sources only. Email works in a local test mode (a file mailbox), or through SMTP or Brevo's HTTPS API; the two real-delivery paths are covered by mock-transport tests only, and there is no bounce handling, MFA or SSO.
- One run executes at a time per process, and throttles live in process memory, so each API role needs a single worker.

The optional free-tier demo deployment ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)) terminates TLS at the host and serves synthetic data only. Free hosts sleep when idle and lose local files on restart, and throttles live in process memory, so it must run as a single instance. A real multi-user service would still require a shared store for throttling and multiple workers, automated backups and restore drills, and a measured verification benchmark. Non-loopback use is refused by the accounts API unless HTTPS is configured.

---

## Documentation and project ownership

| Topic | Where |
|---|---|
| Architecture notes, diagrams, screenshots | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Installation detail | [docs/INSTALL.md](docs/INSTALL.md) |
| Optional free-tier public demo (Render, Neon, Vercel, Brevo) | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| Accounts and security | [docs/ACCOUNTS.md](docs/ACCOUNTS.md) |
| API contract | [docs/API.md](docs/API.md), [docs/openapi.json](docs/openapi.json) |
| Dashboard | [docs/DASHBOARD.md](docs/DASHBOARD.md) |
| n8n scheduling | [docs/SCHEDULING.md](docs/SCHEDULING.md) |
| Synthetic demo data and security fixtures | [docs/DEMO_DATA.md](docs/DEMO_DATA.md) |
| Known limitations | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Design documents | [SOP_V2.1.md](SOP_V2.1.md), [AGENT.md](AGENT.md), `skills/<role>/SKILL.md`, [TEST_PLAN.md](TEST_PLAN.md); migrations in `database/` |

### Copyright

**Created by Marian Sayegh.** A personal portfolio project. © 2026 Marian Sayegh, all rights reserved; published for viewing and evaluation, not open source: see [LICENSE](LICENSE). The notice covers only the original material in this repository (code, documentation, diagrams, screenshots, synthetic demo data). Third-party software keeps its own licenses and is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); none of its source code is included here.
