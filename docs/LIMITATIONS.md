# Known limitations

**Product**
- Local models and free sources only; analysis uses titles and abstracts (full-text analysis is deferred). Verification quality has no reported accuracy: the labelled benchmark is far below the 30 items per metric needed.
- The daily n8n workflow is wired to one project and one 07:00 cron. Per-project schedules, a scheduler-token UI and multi-project scheduling are not built.
- Email: local test mode (a file mailbox) is the only tested path. SMTP code exists but was never run against a real server; there is no bounce handling, MFA, or SSO.

**Security and operations**
- Login/IP throttles and the CSRF key live in process memory; run a single worker per API role. One run executes at a time per process (bounded queue).
- No TLS termination or public deployment path has been exercised; non-loopback use requires HTTPS and `RM_COOKIE_SECURE=1`.
- This repository starts from a sanitized snapshot with no earlier history. The private labelled benchmark is not included (the benchmark tooling is); the two tests that need it are skipped.
- Migrations are forward-only; backups are manual (`pg_dump -Fc`), and a restore drill is not automated.

**Reproducibility and CI**
- Lock files were generated on Python 3.13 (Windows); other Python versions are unsupported. Python wheels are pinned by version, not by hash.
- GitHub Actions use major-version tags (`@v4`), not commit SHAs, and the workflow has been linted (actionlint) but not yet run on GitHub. Browser tests cover Chromium/Edge only.
- No coverage measurement or frontend linting is configured.
