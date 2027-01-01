# Accounts (Stage 18)

Multi-user sign-in for the local API and dashboard. Existing bearer tokens (n8n, scripts) keep working unchanged.

## What is enforced
- **Email**: unique case-insensitively in PostgreSQL (generated `lower(email)` unique key). The account is `pending` until the mailbox link is opened; login is refused before that (and only after a correct password, so the status does not leak).
- **Passwords**: Argon2id with a unique salt per hash (defaults t=3, m=64 MiB, p=4; floor t>=2, m>=19 MiB; `RM_ARGON2_TIME/MEMORY_KIB/PARALLELISM`). 12-128 characters, common and email-equal passwords refused. Hashes are rehashed on login if parameters rise. Plaintext is never stored or logged.
- **Tokens** (verify email, reset password): random, stored only as SHA-256, single use (atomic), expiring.
- **Sessions**: server-side, cookie holds a random id (only its hash is stored). 8 h idle, 14 d absolute, revoked on logout, password change and reset, max 10 per user. Cookie `rm_session`: HttpOnly, SameSite=Strict. With `RM_COOKIE_SECURE=1` it becomes `__Host-rm_session` with Secure.
- **CSRF**: writes made with the cookie need `X-CSRF-Token` and an allowed `Origin`.
- **Rate limits**: per IP (`RM_API_RATE_AUTH_PER_MIN`, 20), per account failed logins (`RM_API_ACCOUNT_FAIL_MAX`, 8 / 15 min), per address mail throttle.
- **Ownership**: every project route, run, report, cache, budget, provider key and scheduler token is scoped to the owner; others get the same 404 as for a missing project.
- Registration, resend and reset answer identically for known and unknown addresses.

## Local setup
Apply migration 008 after a backup:
`docker exec rm_v21_db pg_dump -U rm_admin -Fc researchmind_v21 > backups/pre008.dump` then `python -m backend.researchmind.migrate --db researchmind_v21`.

## Two API roles (never one process)
| Role | Command | Port | Accepts | Notes |
|---|---|---|---|---|
| accounts (browser) | `python scripts/serve_api.py --role accounts` | 8767 | cookie sessions only | Bearer tokens (general and scheduler) are ignored; only `127.0.0.1`/`localhost` Host headers; CORS for `RM_API_CORS_ORIGINS` |
| scheduler (n8n) | `python scripts/serve_api.py --role scheduler` | 8765 | project-scoped scheduler tokens only (`RM_API_SCHEDULER_TOKENS`) | No accounts, no cookies, no CORS; `RM_API_TOKEN_HASHES` ignored; 403 outside eligibility/start-run/read-runs of its one project |
The n8n workflow keeps calling `host.docker.internal:8765`, so it is unchanged. The old combined server (general token plus owner projects on 8765) is retired: there is no way to reach a project without an account session or its own scheduler token. Logs go to `.run/` (git-ignored).

Use `http://localhost:5173` for the dashboard (not 127.0.0.1): cookies are host-scoped, so the dashboard and the accounts API (`VITE_API_URL`, default `http://localhost:8767`) must share the host name `localhost`. Accounts on a non-loopback host or origin need TLS and `RM_COOKIE_SECURE=1`.

## Email
- `RM_MAIL_MODE=local_test` (default): messages are written to `.mailbox/*.json` (`RM_MAILBOX_DIR`); read them with `python scripts/dev_mailbox.py`. The API and UI report this as **simulated**; nothing is emailed.
- `RM_MAIL_MODE=smtp`: needs `RM_SMTP_HOST`, `RM_SMTP_PORT`, `RM_MAIL_FROM`, `RM_SMTP_SECURITY` (starttls|ssl|none), optionally `RM_SMTP_USERNAME`/`RM_SMTP_PASSWORD` (env only). "Sent" means the server accepted the message. Failure returns 503 `email_delivery_failed`. **Real SMTP is not configured or approved here.**
- `RM_MAIL_MODE=brevo_api`: needs `RM_BREVO_API_KEY` and `RM_MAIL_FROM` (env only). One HTTPS POST to Brevo's fixed transactional endpoint; "sent" means HTTP 201. Use it where SMTP ports are blocked (Render free tier). See docs/DEPLOYMENT.md, section 6b.
- `RM_PUBLIC_APP_URL` builds links (`#/verify-email?token=`, `#/reset?token=`); must be https unless localhost.

## Migrating existing projects to an account
Existing projects belong to the legacy owner id (for example `owner`). Move them only with explicit approval, after the account is verified:
1. `python scripts/claim_owner.py --email you@example.test` (dry run: shows counts and the confirmation phrase; `--legacy-owner` defaults to `owner`).
2. Re-run with `--apply` and type the confirmation phrase `MOVE n PROJECT(S) FROM owner TO you@example.test` when asked; add `--update-env` to rewrite `RM_API_SCHEDULER_TOKENS` (owner prefix) and `RM_API_ADMIN_USERS`; the previous file is kept as `.env.before-claim`.
One transaction updates `projects.owner_id` and the idempotency rows only. The scheduler token hash is unchanged, so the n8n credential keeps working. Restart the API afterwards. Back up first.

## Known limits
Throttles and the CSRF key are per process (a restart resets them; the dashboard simply fetches a fresh CSRF token; run a single worker). No MFA. No public deployment: terminate TLS in front and set `RM_COOKIE_SECURE=1` before any non-local use.
