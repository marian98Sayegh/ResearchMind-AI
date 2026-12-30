# ResearchMind V2.1 local API (Stage 9)

Local-only HTTP API over the controller. No deployment, no paid provider, no live research is started by tests.

## Run it (local)
1. Create a database on the isolated server (port 5433) and apply the migrations with `backend/researchmind/migrate.py`; set `RM_DB_NAME` (default `researchmind_v21`).
See also [ACCOUNTS.md](ACCOUNTS.md) for cookie-session accounts.
2. `python scripts/make_api_token.py <user>` prints a token ONCE and a line `RM_API_TOKEN_HASHES=<user>:<sha256>`. Put only that line in `.env` (git-ignored). The token is never stored.
3. `python scripts/serve_api.py` binds `127.0.0.1` (`--role accounts` 8767, `--role scheduler` 8765; see ACCOUNTS.md). A non-loopback host is refused unless `--allow-nonlocal` (there is no TLS; do not use it on a network).
4. Research cycles use the existing local pipeline (loopback Ollama, free sources only: OpenAlex, arXiv). The API only accepts plans with `budget_microusd = 0` and `approved_sources` within those free sources.

## Endpoints (all JSON; all but `/healthz` need `Authorization: Bearer <token>`)
| Method and path | Purpose |
|---|---|
| `GET /healthz` | liveness only (no data) |
| `POST /v1/projects` | create a project with its first plan (awaits approval). Needs `Idempotency-Key` |
| `GET /v1/projects/{id}` | status and coverage |
| `POST /v1/projects/{id}/plan-versions` | propose a changed plan (no effect until approved). Needs `Idempotency-Key` |
| `POST /v1/projects/{id}/plan-versions/{n}/decision` | owner approves or rejects `{"approve": true}`. Needs `Idempotency-Key` |
| `POST /v1/projects/{id}/runs` | start a research cycle; returns `202` at once, work continues on a bounded worker pool. Needs `Idempotency-Key` |
| `GET /v1/projects/{id}/runs/{run_id}` | run status and task counts |
| `GET /v1/projects/{id}/reports/latest` | latest report (structured statements, markdown, staleness) |
| `GET /v1/projects/{id}/metrics` | operational metrics: runs, tasks, tokens, cost, relations, decisions, latest evaluation |

## Security hardening (Stage 10)
| Control | Behaviour | Setting (all optional; safe defaults) |
|---|---|---|
| Local-only bind | `127.0.0.1` by default. A non-loopback bind needs `--allow-nonlocal` AND TLS and must be a private (LAN) address. `0.0.0.0`, `::` and public addresses are always refused | `--host`, `--allow-nonlocal` |
| TLS | `--tls-certfile` and `--tls-keyfile` (both). HSTS is sent only when TLS is on. For a throwaway certificate: `openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 1 -subj /CN=127.0.0.1 -addext subjectAltName=IP:127.0.0.1` | flags |
| Host check | Requests whose `Host` header is not allow-listed get `400 invalid_host` (DNS-rebinding defence) | `RM_API_ALLOWED_HOSTS` (default loopback names) |
| CORS | None by default (same-origin only). Exact origins only; `*`, `null`, paths and non-loopback `http://` are refused at startup. No credentials, methods `GET`/`POST`, headers `Authorization`, `Content-Type`, `Idempotency-Key`. Preflight needs no token | `RM_API_CORS_ORIGINS` |
| Rate limits | Token buckets: per client address (default 300/min), per user (120/min), per user for starting runs (6/min). `429 rate_limited` with `Retry-After` | `RM_API_RATE_*_PER_MIN` |
| Login lockout | 10 failed tokens from one address inside 5 minutes lock that address out (even a valid token gets `429` until the window passes) | `RM_API_AUTH_MAX_FAILURES`, `RM_API_AUTH_WINDOW_SECONDS` |
| Token rotation/expiry | Several hashes per user are allowed; an optional `:YYYY-MM-DD` expiry. Add the new hash, switch clients, remove the old hash | `RM_API_TOKEN_HASHES` |
| Response headers | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: default-src 'none'`, `Cache-Control: no-store`, `Cross-Origin-Resource-Policy: same-origin` | always |
| Body size | 64 KB, counted on the bytes actually received (chunked bodies included) | fixed |

Limits of this design (honest scope): rate limits and lockouts are in-process and per address (`request.client`); `X-Forwarded-For` is deliberately NOT trusted, so behind a reverse proxy every client would share the proxy's address. Run a proxy only with its own limits, or extend this deliberately. State resets when the process restarts. There is no per-token revocation list beyond removing its hash and restarting.

## Smoke test and contract
- `python scripts/smoke_local.py [--tls]` runs the whole flow over real loopback HTTP (and HTTPS) against a throwaway database with the offline fixture pipeline, then drops the database. Exit code 0 means every check passed. It uses no Ollama, network or paid API.
- `docs/openapi.json` is the machine-readable contract (regenerate with `python scripts/export_openapi.py`; a test fails if it drifts). The running server exposes no schema or docs. See `docs/INTEGRATION.md` for the dashboard and n8n requirements.

## Guarantees
- **Authentication:** bearer tokens, only SHA-256 hashes configured, constant-time comparison. No tokens configured means the API will not start. No docs or schema endpoints.
- **Authorization:** a project is visible only to its owner; an unknown project and someone else's project give the identical `404`.
- **Idempotency:** the stored answer is written in the same database transaction as the change. Same key and body replays the original answer; same key with a different body is `409`; concurrent duplicates create one project. Keys are scoped per user. A run's key is the controller's run key (scoped per project): a retry returns the same run.
- **Safe asynchronous execution:** a worker slot is reserved before a run is started (a full pool returns `429` and starts nothing). One run per project (database rule). A heartbeat renews the lease during long local-model calls. A crashed run is marked failed and the next request resumes from the last checkpoint.
- **Logs and errors:** only request id, method, path and status are logged. Request bodies, headers, query strings, exception messages and connection details are never logged or returned; validation errors list field names, never the input.
- **Limits:** request bodies over 64 KB are refused. There is no rate limiting or TLS yet (Stage 10).

## What the results do and do not mean
- **Full-text analysis is deferred.** Findings come from titles and abstracts only.
- **Relation thresholds are uncalibrated.** Overlap bands and direction wording are not tuned on a labeled relation set; no relation accuracy is claimed.
- **Statistical acceptance is pending.** The labeled benchmark has 3 positive and 3 negative items; every rate is "insufficient sample" below 30 per metric. Verification quality is therefore not validated.
- **Replication is not claimed.** Similar wording is never independent replication. `possible_independent_replication` in metrics means a structural match (same reported quantity and at least two shared context fields, different papers). It has not been independently confirmed. The API never uses the bare name `independent_replication`.
- Candidate contradictions are flagged for review and both findings are kept; no winner is declared.
- Every report and metrics response carries these statements in `disclosures`.
