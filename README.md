# ResearchMind AI V2.1

**Created by Marian Sayegh.** A personal portfolio project (© 2026 Marian Sayegh, all rights reserved; published for viewing and evaluation, not open source: see [LICENSE](LICENSE)). Third-party software keeps its own licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

A local, autonomous multi-agent academic research platform: it searches free sources, extracts claims with citations, verifies them against the evidence, debates conflicts and writes a report whose every statement is traceable. **Local models and free sources only: no paid API is reachable through the API or the dashboard** (budget is fixed at $0; the optional Anthropic pilot code is gated and off by default).

Status: working local system, not a deployed service. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) before relying on it.

![ResearchMind landing page](docs/images/landing.png)

| Fixture demo (synthetic data) | My projects (test account) |
|---|---|
| ![Fixture demo overview](docs/images/demo-overview.png) | ![My projects](docs/images/my-projects.png) |

## Architecture
```
Dashboard (React/Vite, :5173) ── cookie session ──► Accounts API (FastAPI, role=accounts, :8767)
n8n daily schedule (Docker)  ── scheduler token ──► Scheduler API (FastAPI, role=scheduler, :8765)
                                                          │            both: Controller (the only writer)
                              PostgreSQL 16 + pgvector (:5433) ◄───────┘   gates · leases · budgets · quotas · cache
                              Research → Analysis → Verification → Debate → Synthesis (roles are pure functions; ports for sources/models)
```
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
