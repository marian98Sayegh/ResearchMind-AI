# Public demo deployment (free tier)

This puts a **read-only, synthetic-data demo** of ResearchMind on the internet for portfolio visitors. It is a demo host, not a research host:
live research, model routing and provider keys are switched off **in the server**, not only in the interface. Research stays on your own machine.

Nothing in this repository creates a cloud account, deploys, or spends money. You perform the steps in section 4 yourself.

## 1. Free-tier facts (checked 2027-01-01; re-check at signup, providers change these)

| Service | Used for | Limits that matter | Source |
|---|---|---|---|
| Render (Free web service) | API + built dashboard | 750 free instance hours per month per workspace; spins down after 15 minutes without traffic, ~1 minute to wake; filesystem is lost on restart; **no pre-deploy command on free services** (the image migrates and seeds on start instead) | render.com/docs/free, render.com/docs/deploys |
| Neon (Free plan) | PostgreSQL + pgvector | Docs now say 1 GB storage and 100 compute-hours per project per month; older pages say 0.5 GB. Compute suspends after 5 idle minutes (cannot be turned off); first query after that takes a moment | neon.com/docs/introduction/plans |
| Brevo (Free) | verification e-mail (HTTPS API, port 443; Render's free tier blocks SMTP) | 300 e-mails per day; a "Sent with Brevo" footer is added; you must verify your sender address | brevo.com, help.brevo.com |
| Vercel (Hobby) | static dashboard + `/v1` rewrite | personal, non-commercial use only; proxied requests time out after 30 seconds | vercel.com/docs/limits |
| GitHub Actions | CI, config check, manual warm-up | free minutes for private repositories are limited; the workflows here are short | github.com/pricing |

Consequences: the first visitor after a quiet period waits about a minute (Render) plus a moment (Neon). Use the **Warm up the demo** workflow (manual) a minute before sharing the link. Budget: **$0**, none of these steps needs a card if you stay on the free plans (Render and Neon may ask for one at signup: if a card is demanded, stop and say so).

## 2. What runs where

```
Visitor -> https://<project>.vercel.app
             |  static dashboard (Vite build, VITE_SAME_ORIGIN=1, VITE_PUBLIC_DEMO=1)
             |  /v1/*  --rewrite-->  https://<service>.onrender.com/v1/*   (same origin for the browser, so the session cookie is first-party)
             v
         Render (Docker): scripts/serve_cloud.py  ->  Neon PostgreSQL (DATABASE_URL, TLS required)
```

Fallback that needs no Vercel: open the Render address directly. The same image also serves the dashboard (`RM_SERVE_FRONTEND_DIR`), so `https://<service>.onrender.com` is a complete single-origin site.

## 3. Safety model (what the code enforces)

* `RM_DEPLOY_MODE=public_demo` builds the API with `mode="public_demo"` and a Controller created with `research_enabled=False`. `start_run` raises in the Controller itself, so the API, a script or a scheduler cannot start research. The run, routing and provider-key routes answer 403 `disabled_in_public_demo`; the pipeline factory raises, so Ollama and provider clients are never constructed. The image contains no provider client library.
* The server refuses to start if it holds bearer tokens, scheduler tokens, admin users, a provider key, simulated mail, a non-https public address, no proxy setting, or no sign-up ceilings (`backend/researchmind/cloud.py`).
* Anonymous visitors are the synthetic demo owner, **GET only**, on a fixed list of project views. They own exactly one project (the synthetic one). Any other project answers 404 exactly like a missing one. A visitor with a stale cookie or bad token gets 401, not demo access. Anonymous demo requests are rate-limited per client address.
* Members (verified e-mail, Argon2id, server-side sessions, CSRF, `__Host-` Secure cookie) see only their own projects. Open registration is capped: `RM_MAX_SIGNUPS_PER_DAY`, `RM_MAX_USERS`, `RM_SIGNUPS_PER_IP_PER_HOUR`, `RM_MAX_PROJECTS_PER_USER`, on top of the existing per-address auth limits and per-address mail throttles.
* `DATABASE_URL` hosts other than loopback must use TLS (`sslmode=require` default; `disable/allow/prefer` refused). Use Neon's **direct** (non-pooled) connection string.
* Client addresses come from `X-Forwarded-For` read from the right, `RM_TRUST_PROXY_HOPS` entries deep. A wrong value is the main thing to verify after deploy (section 6).
* Scheduled research: none. No workflow schedules anything; the n8n schedule is not part of this deployment.

## 4. Environment variables (Render)

Secrets are entered in the Render dashboard (`sync: false` in `render.yaml`); never put them in Git.

| Variable | Value | Secret |
|---|---|---|
| `DATABASE_URL` | Neon direct connection string (`postgresql://user:pass@ep-xxx.<region>.aws.neon.tech/neondb?sslmode=require`) | yes |
| `RM_PUBLIC_APP_URL` | `https://<project>.vercel.app` (or the Render address in fallback mode) | no |
| `RM_API_CORS_ORIGINS` | same value as `RM_PUBLIC_APP_URL` | no |
| `RM_API_ALLOWED_HOSTS` | `<service>.onrender.com` (no scheme) | no |
| `RM_BREVO_API_KEY` | a Brevo **API key** (starts with `xkeysib-`; not the SMTP key) | yes |
| `RM_MAIL_FROM` | the verified sender, e.g. `ResearchMind <you@yourmail.example>` | no |
| `RM_TRUST_PROXY_HOPS` | `2` with the Vercel rewrite, `1` Render-only; **verify** | no |
| `RM_MAX_SIGNUPS_PER_DAY`, `RM_MAX_USERS`, `RM_SIGNUPS_PER_IP_PER_HOUR`, `RM_MAX_PROJECTS_PER_USER` | `20`, `200`, `3`, `3` (preset in `render.yaml`) | no |
| `RM_DEPLOY_MODE`, `RM_BEHIND_TLS_PROXY`, `RM_SERVE_FRONTEND_DIR`, `RM_MAIL_MODE` (= `brevo_api`) | preset in `render.yaml` / the image | no |

## 5. Setup steps (you do these; about 40 minutes)

1. **GitHub.** Put the repository in a GitHub repository you own (Render and Vercel read it; a private one works). Secrets never go into it: they are entered only in the providers' dashboards.
2. **Neon.** Sign up (free plan) -> create a project (pick the region closest to your Render region) -> Connection details: turn **Connection pooling off**, copy the connection string. Nothing else: the image creates the tables (it runs `CREATE EXTENSION vector` through migration 002).
3. **Brevo.** Sign up (free) -> Senders & IP -> add and verify your sender e-mail address -> SMTP & API -> **API keys** tab -> create an API key (the SMTP tab is not used: Render's free web services block outbound SMTP ports 25, 465 and 587, so delivery uses Brevo's HTTPS API on port 443). Enter it only in Render's secret field `RM_BREVO_API_KEY`.
4. **Render.** New -> Blueprint -> pick the repository (it reads `render.yaml`) -> enter the secrets from section 4 when asked -> create. Choose the **Free** instance type and the same region family as Neon. Use *Manual Deploy* (auto-deploy is off). The first start runs migrations and seeds the synthetic project, then serves. Note the `https://<service>.onrender.com` address.
5. **Edit `frontend/vercel.json`.** Replace `REPLACE-WITH-YOUR-RENDER-HOST.onrender.com` with your Render host; run `python scripts/check_deploy_config.py --strict`; commit to your private repository.
6. **Vercel.** Add New Project -> import the repository -> **Root Directory: `frontend`** -> framework Vite (settings come from `vercel.json`) -> Deploy. Note `https://<project>.vercel.app`.
7. **Back in Render**, set `RM_PUBLIC_APP_URL` and `RM_API_CORS_ORIGINS` to the Vercel address and `RM_API_ALLOWED_HOSTS` to the Render host, then redeploy manually.
8. **GitHub Actions.** Nothing to configure: `deploy-check.yml` validates the image and config on changes; `warm-up.yml` is run by hand from the Actions tab.

## 6. First-deploy verification

1. `https://<service>.onrender.com/healthz` -> `{"ok":true}`; `/readyz` -> `{"ok":true}` (database reachable).
2. `https://<project>.vercel.app/v1/meta` -> `"mode":"public_demo"`, `"research_enabled":false`, `"demo_available":true`.
3. **Proxy hops.** Open `https://<project>.vercel.app/v1/client-address`. `address` must be *your* public address and `forwarded_entries` must equal `trusted_hops`. If `address` is wrong or `forwarded_entries` differs, set `RM_TRUST_PROXY_HOPS` to `forwarded_entries` and redeploy. (Too high lets a visitor forge their address; too low makes everyone share one rate limit.)
4. Landing page shows **Explore Demo**; it opens the synthetic project with the "read-only demo" notice; Runs shows "switched off"; no write control appears.
5. Register with a real address -> the e-mail arrives (check spam) -> verify -> sign in -> create a project; "Start run" must say research is off. If the browser loses the session after sign-in, Vercel did not pass the cookie through: use the Render address (fallback) as the public link and set `RM_PUBLIC_APP_URL`/`RM_TRUST_PROXY_HOPS=1` accordingly.
6. From a shell: `curl -i -X POST https://<project>.vercel.app/v1/projects/<demo id>/runs -H "Idempotency-Key: abcdefgh12"` -> 401 (anonymous) and, signed in, 403 `disabled_in_public_demo`.

## 6a. Troubleshooting: `GET /healthz 400` or `400 invalid_host`

* Every request except `GET/HEAD /healthz` must arrive with a `Host` name listed in `RM_API_ALLOWED_HOSTS` (DNS-rebinding defence). `/healthz` alone answers any Host, because it returns a constant and platform probes (and the container's own check on `127.0.0.1`) do not use your name. `/readyz` stays protected.
* Render sends the service's `<name>.onrender.com` name as `Host` for health checks when no custom domain is verified (render.com/docs/health-checks). So `RM_API_ALLOWED_HOSTS` must be exactly that host: no `https://`, no path, no wildcard, no port. Copy it from the service page in Render; a name with a random suffix (`researchmind-demo-ab12.onrender.com`) is the usual mistake.
* If the browser gets 400 `invalid_host` on `/v1/...` through Vercel, the rewrite sends Render's host, so the same value applies; the Vercel host is **not** needed in `RM_API_ALLOWED_HOSTS`, only in `RM_API_CORS_ORIGINS`.

## 7. Rollback, cost guards, operations

* Roll back: Render -> Deploys -> redeploy a previous build; Vercel -> Deployments -> Promote a previous one. Migrations are additive and recorded with hashes; this release adds none.
* Stop everything: suspend the Render service (the demo disappears, nothing is billed). Delete the Neon project to remove all data.
* Too much sign-up traffic: lower `RM_MAX_SIGNUPS_PER_DAY` (takes effect on redeploy). A full ceiling answers 503 `signups_paused` for everyone, known or not.
* Keep the demo data synthetic: the only seeded project is the fixture demo (`backend/researchmind/demo.py`). Members' own projects hold what they type.
* Privacy: the server stores e-mail addresses (lower-cased), display names and Argon2id hashes. Tell visitors (the demo banner does) that this is a portfolio demo.

## 8. Known limits (stated, not hidden)

* Free hosting sleeps: first load after idle takes about a minute. The in-memory rate limits and CSRF key reset on each restart (single instance only; do not scale out).
* CAPTCHA is not implemented; abuse protection is ceilings plus rate limits plus verified e-mail.
* Only the fixture demo project is seeded; it shows supported, contradicting and unreviewed findings but not every verdict type.
* The Vercel rewrite and Render proxy header behaviour could not be tested here without deploying; section 6 lists the checks that decide it.


## 6b. Troubleshooting: `smtp delivery failed: TimeoutError` and `POST /v1/auth/register 503`

**Cause.** Render's free web services block outbound traffic on SMTP ports 25, 465 and 587 (changelog, September 2025; render.com/docs/outbound-connections), so an SMTP connection to Brevo on 587 simply times out. Nothing is wrong with the database or the health check.

**Fix (no cost).** Use Brevo's HTTPS transactional API, which goes out on port 443:

1. Brevo -> SMTP & API -> API keys -> create a key. Your sender address must already be verified in Brevo (Senders & IP); an unverified sender is refused by Brevo.
2. Render -> the service -> Environment:
   - `RM_MAIL_MODE` = `brevo_api`
   - `RM_BREVO_API_KEY` = the API key (secret; never paste it into chat, Git or logs)
   - `RM_MAIL_FROM` = `ResearchMind <your-verified-sender@example.com>`
   - delete `RM_SMTP_HOST`, `RM_SMTP_USERNAME`, `RM_SMTP_PASSWORD`, `RM_SMTP_PORT`, `RM_SMTP_SECURITY` (no longer used)
3. Manual Deploy. The first start applies migration `009_mail_api_mode.sql`, which only widens the allowed values of `email_log.mode`; no row is changed.

**Reading the log.** The mailer logs only an error class, never the address, the link or the key: `brevo delivery failed: http 401` = wrong or revoked API key; `http 400` = sender not verified or malformed; `http 403`/`429` = account or daily limit; `TimeoutError`/`URLError` = network. A failure is still answered as 503 `email_delivery_failed`; nothing is ever reported as sent unless Brevo answered 201.
