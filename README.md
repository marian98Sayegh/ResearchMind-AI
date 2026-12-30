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

## Quick start (details: [docs/INSTALL.md](docs/INSTALL.md))
Requires Python 3.13, Node 22+, Docker (for PostgreSQL).
```bash
python scripts/bootstrap.py --start-db       # .venv + pinned deps + npm ci + .env (random DB password) + database
.venv/bin/python scripts/serve_api.py --role accounts       # Windows: .venv\Scripts\python.exe ...
cd frontend && npm run dev                                  # http://localhost:5173/#/register
python scripts/dev_mailbox.py                               # the verification link (local test mode: nothing is emailed)
```

## Tests and CI
`pytest` (unit + PostgreSQL integration), `cd frontend && npm run ci` (types, vitest, build), `npm run e2e` (Playwright: register, verify, log in, create a project, log out). GitHub Actions (`.github/workflows/ci.yml`) runs all of them plus `pip-audit`, `npm audit` and a gitleaks scan.

## Safety rules the code enforces
No secrets in the repository (`.env`, `.secrets/` are git-ignored; a test fails if a live secret is tracked) · project data visible only to its owner · scheduler tokens act for one project only · every state-changing call is idempotent · a report can only cite a PASS verification · nothing is sent by email in local test mode, and the UI says so.

## Copyright
© 2026 Marian Sayegh. All rights reserved. The notice in [LICENSE](LICENSE) covers only the original material in this repository (code, documentation, diagrams, screenshots, synthetic demo data). Third-party dependencies are listed with their licenses in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); none of their source code is included here.
