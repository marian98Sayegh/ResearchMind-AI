# Architecture

Diagrams are Mermaid (rendered by GitHub). They describe the code in this repository; the design intent behind each role is in `AGENT.md`, `SOP_V2.1.md` and `skills/*/SKILL.md`.

## Technology
| Layer | Choice |
|---|---|
| Dashboard | React 18, TypeScript, Vite; types generated from `docs/openapi.json` |
| API | FastAPI (two processes, one per role), Pydantic v2, Argon2id (argon2-cffi) |
| Core | Controller (only writer), pure-function agent roles behind ports (source, model, embedder, clock) |
| Data | PostgreSQL 16 + pgvector, forward-only SQL migrations with recorded hashes |
| Scheduling | n8n (optional), project-scoped bearer token |
| Quality | pytest (unit + PostgreSQL integration), vitest, Playwright, pip-audit, npm audit, gitleaks, GitHub Actions |

## Key design decisions
- **One writer.** Only the Controller changes state, so gates (plan approval, quotas, budget, ownership) cannot be bypassed by a role, an endpoint or a script.
- **PostgreSQL is the only source of truth.** Runs, tasks, checkpoints and the result cache live there; a crashed run is recovered from its lease, and a stale worker's commit is refused.
- **Evidence before assertion.** A claim needs a verbatim quote that code finds in the evidence; a report can cite only a PASS verification (enforced by a composite foreign key), and unverified claims are never rendered as findings.
- **Two API roles, never one process.** The browser API has cookie sessions and no bearer tokens; the n8n API has one project-scoped token and no accounts.
- **Honest labelling.** Simulated email says it is simulated; demo data is labelled SYNTHETIC; unknown values show "—"; the landing-page animations say they are illustrations.

## Screenshots
Landing and account pages come from a throw-away test account; the project views come from the built-in **fixture demo** (synthetic data: the banner says so and every paper, claim and finding is labelled "Synthetic demo text"; see [DEMO_DATA.md](DEMO_DATA.md)), not from real research.

| | |
|---|---|
| ![Landing page](images/landing.png) | ![How it works](images/how-it-works.png) |
| ![Meet the agents](images/agents.png) | ![Register](images/register.png) |
| ![Sign in](images/sign-in.png) | ![My projects](images/my-projects.png) |
| ![Fixture demo: overview](images/demo-overview.png) | ![Fixture demo: live lab](images/demo-live-lab.png) |
| ![Fixture demo: report](images/demo-report.png) | ![Fixture demo: report findings, each labelled as synthetic](images/demo-report-findings.png) |
| ![Fixture demo: contradictions](images/demo-contradictions.png) | |

## 1. Components and trust boundaries
```mermaid
flowchart LR
  subgraph Browser
    UI["Dashboard<br/>React + TypeScript (Vite)"]
  end
  subgraph Host["Your machine (loopback only)"]
    ACC["Accounts API<br/>FastAPI, role=accounts :8767<br/>cookie sessions only"]
    SCH["Scheduler API<br/>FastAPI, role=scheduler :8765<br/>project-scoped bearer token only"]
    CTL["Controller<br/>the only writer: gates, leases,<br/>budgets, quotas, cache"]
    DB[("PostgreSQL 16 + pgvector<br/>sole source of truth")]
    MAIL[/"Local test mailbox<br/>(.mailbox/, nothing is sent)"/]
  end
  N8N["n8n daily schedule<br/>(Docker)"]
  SRC["Free sources<br/>OpenAlex, arXiv"]
  LLM["Local model<br/>(Ollama)"]
  UI -- "HttpOnly cookie + CSRF header" --> ACC
  N8N -- "Authorization: Bearer (one project)" --> SCH
  ACC --> CTL
  SCH --> CTL
  ACC -. "verification / reset links" .-> MAIL
  CTL --> DB
  CTL -- "run cycle" --> SRC
  CTL -- "run cycle" --> LLM
```
Boundaries: the browser API never honours bearer tokens; the scheduler API has no accounts, cookies or CORS and a scheduler token can only call eligibility, start-run and read-runs for its one project. Every project route is scoped to its owner (other users get the same 404 as for a missing project).

## 2. One research cycle
```mermaid
flowchart TD
  A["Eligibility check<br/>(approved plan, quota, no open run)"] --> B["Research<br/>search free sources, de-duplicate"]
  B --> C["Analysis<br/>claims with quotes and numbers"]
  C --> D["Code checks<br/>quote in evidence, numbers, access level"]
  D --> E["Verification<br/>PASS / FAIL / INSUFFICIENT_EVIDENCE"]
  E --> F["Redundancy and contradiction<br/>nearest claims only"]
  F --> G{"Conflict?"}
  G -- yes --> H["Bounded debate, then human review"]
  G -- no --> I
  H --> I["Synthesis<br/>structured statements, each with claim ids"]
  I --> J["Report rendered by code<br/>cites PASS verifications only"]
  J --> K["Evaluation and optimization proposals"]
  K --> L[("Commit: results, cache, usage<br/>in one transaction")]
```
Cheapest check first; unchanged papers are served from the cache; the budget is $0 (local models) and a new plan version never resets spending.

## 3. Registration, verification and sign-in
```mermaid
sequenceDiagram
  actor U as User
  participant D as Dashboard
  participant A as Accounts API
  participant P as PostgreSQL
  participant M as Mailer (local test or SMTP)
  U->>D: email + password
  D->>A: POST /v1/auth/register
  A->>P: user (pending, Argon2id hash), token hash
  A->>M: link with one-time token
  A-->>D: same answer for known and unknown addresses
  U->>D: opens link (token in the URL fragment)
  D->>A: POST /v1/auth/verify-email
  A->>P: single-use UPDATE ... RETURNING, account active
  U->>D: email + password
  D->>A: POST /v1/auth/login
  A->>P: session (hash of random id), 8 h idle / 14 d absolute
  A-->>D: Set-Cookie HttpOnly SameSite=Strict + CSRF token
  D->>A: writes carry X-CSRF-Token and an allowed Origin
```

## 4. Scheduled run
```mermaid
sequenceDiagram
  participant N as n8n (cron)
  participant S as Scheduler API
  participant C as Controller
  N->>S: GET /v1/projects/{id}/eligibility
  S->>C: decided from persisted state only
  alt eligible
    N->>S: POST /v1/projects/{id}/runs (Idempotency-Key)
    S->>C: lease, run cycle on a bounded worker
    N->>S: GET /v1/projects/{id}/runs/{run}
  else not eligible
    S-->>N: reason (target met, daily cap, open run, ...)
  end
```

## Data model
Migrations `database/001..008`: projects, plan versions, runs with lease epochs, papers, evidence (append-only), claims, verifications, debates, reports with FK-enforced citations, result cache, budgets (integer micro-USD), accounts, sessions, auth tokens (hashes only), audit log (append-only). See `docs/API.md` and `docs/openapi.json` for the HTTP contract.
