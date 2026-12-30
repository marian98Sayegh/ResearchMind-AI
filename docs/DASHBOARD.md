# ResearchMind dashboard (Stage 11)

React + TypeScript (Vite). It talks only to the FastAPI contract in `docs/openapi.json`; types are generated from that file
(`npm run gen:types`), and a test fails if the client calls a path the contract does not have.

## Two separate worlds

| | Real research | Fixture demo |
|---|---|---|
| Database | `researchmind_v21` | `researchmind_v21_demo` |
| Server | `scripts/serve_api.py --role accounts` (port 8767, `mode=local`, cookie sessions) | `scripts/serve_demo.py` (port 8766, `mode=fixture_demo`) |
| Data | whatever you research with local Ollama + free sources | **synthetic**: invented abstracts, a rule-based stand-in model, cost $0 |
| Dashboard banner | blue, "REAL RESEARCH DATABASE" | amber, "FIXTURE DEMO" |
| Sign-in | your account (register, verify by email link, log in) | random, printed once when the demo server starts |

The banner comes from the server (`GET /v1/meta`), not from a client setting, so a demo can never be mistaken for real data. The real
database is never seeded.

## Start (Windows, from the project root)

Prerequisites: the Postgres container on port 5433 is running (`docker compose up -d db`), `.venv` exists, Node 20+.

```powershell
# 1. one time: create + migrate both dev databases (idempotent; refuses port 5432 and any name outside researchmind_v21*)
.venv\Scripts\python.exe scripts\setup_dev_db.py            # real
.venv\Scripts\python.exe scripts\setup_dev_db.py --demo     # demo

# 2. one time: frontend dependencies
cd frontend; npm install; cd ..

# 3a. try the dashboard with the labeled fixture demo (no Ollama, no network, no cost)
.venv\Scripts\python.exe scripts\seed_demo.py               # idempotent
.venv\Scripts\python.exe scripts\serve_demo.py              # prints a demo token ONCE; keep this terminal open

# 3b. or use the real API (needs your own token hash and, for runs, local Ollama)
.venv\Scripts\python.exe scripts\make_api_token.py me       # prints the token once + the hash line for .env
#   put the printed  RM_API_TOKEN_HASHES=me:<hash>  and  RM_API_CORS_ORIGINS=http://localhost:5173  in .env (git-ignored)
.venv\Scripts\python.exe scripts\serve_api.py

# 4. the dashboard (second terminal)
cd frontend; npm run dev                                    # http://localhost:5173
```

Open <http://localhost:5173> and register or sign in (see `docs/ACCOUNTS.md`). The API-token form (demo server, scripts) is under "Developer access" on the sign-in page; it only works with servers that still accept bearer tokens, such as the fixture demo.
The `RM_API_CORS_ORIGINS` default for the demo server is already `http://localhost:5173`; the real server allows no origin until you set it.
Use `localhost`, not `127.0.0.1`, for the dashboard: CORS origins are matched exactly.

## What you can do

* **Projects**: list, create (free sources only, budget $0; the server rejects anything else).
* **Plan**: see every plan version with its state (pending / approved / rejected); approve or reject a pending one.
* **Runs & activity**: start a run (needs an approved plan), watch status (polled every 3 s at most, longer after errors), runs table, per-agent
  task counts, model, tokens, latency, retries and cost per task. Unknown values show "—", never a guessed number.
* **Report**: findings, divergent findings (kept, not resolved), hypotheses, limitations, coverage notes. Each `[n]` expands to the claim,
  its verbatim quote, paper, context, verification verdict and the evidence. A stale report is flagged.
* **Contradictions**: candidate contradictions with both sides, context, and the debate decision (usually "needs_human_review").
* **Metrics**: operational counts, usage, relation labels exactly as served (`possible_independent_replication` means only a structural match),
  stale relations. Nothing here is an accuracy score.

## Stopping, claim types and evaluation origin

* **Stopping**: a run is refused (HTTP 409 `stopping_criteria_met`) when the active plan's target of verified papers is reached AND nothing is unfinished
  (no paper to analyse, no claim to verify, report current). The dashboard disables **Start run** and says why. Approving a plan version with a higher
  target re-opens runs. Only the numeric target is machine-enforced; the plan's written stopping criteria are shown but cannot be checked by code.
* **Claim type** (`claim_type`, migration 006): `empirical_finding` (a result of the study), `background`, `method_contribution`, or `unclassified`
  (claims analysed before the migration; never guessed afterwards). The report lists **Findings** only when every cited claim is an empirical finding;
  background and unclassified claims have their own sections. Each statement shows the cited claims' author wording, reported context, quantities,
  limitations and uncertainty, written by code from the stored claim, so a paraphrase cannot drop them.
* **Evaluation origin**: local runs are recorded as `live`; synthetic runs as `fixture`. An evaluation an earlier version recorded as `fixture` for a real
  local model is shown as a live run with an explanatory note; the stored record is not changed.

## Safety properties (each has a test)

* The bearer token lives only in the API client object in memory; never in web storage, cookies, the URL or logs. Reloading signs you out.
* Every API string is rendered as inert text (no `innerHTML`/`dangerouslySetInnerHTML`); links must be http(s); control and bidi characters are stripped.
* HTTP 429: reads wait out `Retry-After` (bounded), writes are never retried silently; a retried write reuses its `Idempotency-Key`; polling pauses.
* Disclosures from the server are always shown with the report, contradictions and metrics; if they are missing the page shows a warning instead.
* Strict `Content-Security-Policy` meta tag; requests use `credentials: "omit"` and `Referrer-Policy: no-referrer`.

## Tests

```powershell
cd frontend
npm run typecheck ; npm test              # 42 offline tests (client, sanitizing, polling, components, contract)
npm run build
cd ..
.venv\Scripts\python.exe scripts\test_dashboard_integration.py   # frontend client + UI against a real API on a throwaway DB
.venv\Scripts\python.exe -m pytest -q                            # whole backend, includes the line above when node_modules exists
```

## Known limits

* The dashboard cannot propose a new plan version (the API can); creating a project makes version 1.
* Report text is shown as plain text, not rendered markdown (deliberate: structured statements carry the citations).
* Dev server only; there is no production hosting or deployment in scope. Fixture-demo claims about papers are synthetic.

## Admission, blocked runs and claim typing (Stage 13)
- **Target slots**: an accepted paper holds a target slot unless verification rejected it (it produced claims and every one currently FAILs). Rejected papers keep all claims, verdicts and history; they just stop blocking a replacement. The **daily cap** still counts every paper accepted that day (plan timezone), rejected or not.
- **Blocked runs**: when work remains but no queued paper can be admitted (daily cap or no open slot), `stopping.runs_needed` is false, `stopping.blocked_by` is `daily_cap` or `target_slots`, `stopping.reason` explains why, and `POST /runs` answers 409 `run_blocked`.
- **No needless search**: each run first admits queued papers; the search runs only when queued plus unanalysed papers are fewer than the verified papers still needed (`search_skipped` in the run checkpoint).
- **Claim type**: code demotes an `empirical_finding` that describes a review's own corpus or method (for example "141 primary studies") to `method_contribution`, and an unmeasured sweeping statement about the field to `background`. It never promotes a claim.
- **Reported context**: a context entry is kept only if the cited evidence itself states it; anything else is dropped, so missing context stays missing.

## Model routing: Local, Cloud, Hybrid (Stage 14)
- **Default**: every agent uses local Ollama at $0. A project with no approved routing behaves exactly as before.
- **Per agent**: `analysis`, `verification` and `synthesis` each get their own provider and model (code-only agents never call a model). The mode (`local` all Ollama, `cloud` all paid, `hybrid` a mix) is derived from, and must match, the assignments.
- **Paid use needs explicit approval** (Models tab, or `POST /v1/projects/{id}/routing/{version}/decision`): `confirm_paid: true` AND `confirm_budget_microusd` equal to the active plan's budget (which must be > 0, with `max_concurrency` 1 and a budget that covers one call's worst-case reservation). The approval is recorded for that plan version and budget; changing either makes the approval stale and runs are refused (`routing_not_approved`) until it is approved again.
- **Prices are yours**: a paid assignment must carry both prices (micro-USD per million tokens); nothing is looked up or guessed. The existing database reservation, settlement and budget ceiling apply unchanged, so every paid call is reserved first and its real tokens and cost are booked against the agent's model id.
- **No fallback**: a missing key (`provider_key_missing`), a stale approval or a failing provider never switches that agent to another model, paid or free. The task retries or fails on the same provider.
- **Caching**: cache keys include each agent's model id, so a changed model never reuses another model's answer, and an unchanged agent keeps its cache.
- **Keys**: stored only on the backend in `.secrets/provider_keys.json` (git-ignored, owner-only permissions; set `RM_SECRETS_FILE` to move it) or via `RM_KEY_<PROVIDER>` in the environment. They are never written to the database, a response or a log, and cannot be read back. Only users listed in `RM_API_ADMIN_USERS` (comma-separated) can set or remove a key; unset means nobody can through the API. For a real deployment put an OS or cloud secret manager behind `SecretStore`.
- **Plans may now carry a budget** (a proposal the owner approves). A plan with a budget but no approved paid routing still cannot run (the local guard requires budget 0).
- Tests use mocks only; no paid call has ever been made.
