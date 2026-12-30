# Daily scheduling with n8n (Stage 15)

The workflow `n8n/researchmind_v21_daily.workflow.json` is **disabled** (`"active": false`) and has not been imported anywhere. It is a separate, new workflow with no id, so importing it can never overwrite a V1 workflow. Regenerate it with `python scripts/build_n8n_workflow.py <project_id> [base_url]`.

## What it does (07:00 Asia/Jerusalem, once a day)
`Schedule` -> `GET /v1/projects/{id}/eligibility` -> **Eligible?** -> yes: `POST /v1/projects/{id}/runs` -> wait 5 min -> `GET .../runs/{run_id}`; no: a "Skipped" node records the server's reason code. It never reads reports, approves plans, changes routing, or touches another project.

## Eligibility (read-only, decided by the server from persisted state)
The project is ACTIVE with an approved plan; no other run holds the lease (an interrupted run whose lease expired is resumed, not duplicated); today's scheduled run has not already happened; the approved target is not met and the daily cap / target slots still admit a paper; the budget is $0 (local) or has headroom; an approved paid routing still matches the plan and budget and its provider key is stored. Local inference at $0 is the default. The start call **re-checks all of this** (`409 not_eligible` with a `reason_code`), so a mis-built workflow cannot run anything the dashboard could not.

## Duplicates, overlap, resume
The server derives one idempotency key per project per plan-timezone day (`sched-<project>-<date>`) and ignores any client key for scheduler tokens, so repeated triggers replay or are refused. One live run per project is a database rule. A run whose lease expired is taken over (new lease epoch) and continues from its last persisted checkpoint; a run that ended `partial` continues from its checkpoint the next day.

## Authentication
A **project-scoped scheduler token**: `python scripts/make_scheduler_token.py <owner_user> <project_id> [expiry]` prints the token once and the `.env` line `RM_API_SCHEDULER_TOKENS=owner:<sha256>:<project>[:expiry]` (only the hash is stored). It acts as the owner for that one project and only for eligibility, starting a run and reading runs; any other call is `403 forbidden_scope`. In n8n create a **Header Auth** credential named `ResearchMind V2.1 scheduler (project-scoped)` (name `Authorization`, value `Bearer <token>`). The token is never in the workflow JSON.

## Docker to the API
n8n runs in Docker; on Docker Desktop the host is `host.docker.internal`. Keep the API on `127.0.0.1` and add that exact host name: `RM_API_ALLOWED_HOSTS=127.0.0.1,localhost,host.docker.internal` (the Host check refuses everything else). If your Docker setup cannot reach the host's loopback, do not widen the bind without TLS (see `docs/API.md`); use a private address with `--allow-nonlocal` and TLS instead.

## Enabling (needs your explicit approval)
1. Add the scheduler-token line and `RM_API_ALLOWED_HOSTS` to `.env`; restart the API.
2. Import the JSON in n8n, attach the credential, run it once manually if you want to see the "Skipped"/start path, then switch it on.
Tests (mocks only) simulate the workflow against the API with the container's Host header; nothing here has touched n8n or Docker.
