# Installation

## Supported toolchain
| Tool | Version | Notes |
|---|---|---|
| Python | 3.13 (`.python-version`) | dependencies are pinned for 3.13: `requirements.lock`, `requirements-dev.lock` |
| Node | 22+ (`frontend/.nvmrc`, `engines`) | `npm ci` uses `frontend/package-lock.json` |
| Docker | Compose v2 | only for PostgreSQL 16 + pgvector (image pinned by digest); any PostgreSQL 16 with pgvector on the port in `.env` also works |
| OS | Windows 11, Linux, macOS | CI runs Linux; development was done on Windows |

## One command
```bash
python scripts/bootstrap.py --start-db
```
Creates `.venv`, installs the pinned dependencies, runs `npm ci`, writes `.env` from `.env.example` with a **freshly generated database password** (never overwrites an existing `.env`, never prints the password), starts the database container and creates and migrates `researchmind_v21`. Options: `--check` (toolchain only), `--runtime-only`, `--skip-frontend`, `--db-port N`, `--relock` (regenerate the lock files). Port 5432 is refused by design.

## Run
```bash
python scripts/serve_api.py --role accounts      # browser API on 127.0.0.1:8767
cd frontend && npm run dev                       # dashboard on http://localhost:5173  (use localhost, not 127.0.0.1)
```
Open `http://localhost:5173/#/register`. In the default **local test mode** nothing is emailed: run `python scripts/dev_mailbox.py` and open the link it prints. The n8n-facing `--role scheduler` API and the owner-project migration are described in [ACCOUNTS.md](ACCOUNTS.md) and [SCHEDULING.md](SCHEDULING.md).

## Tests
```bash
pytest                                 # needs the database container (tests create and drop their own throw-away databases)
cd frontend && npm run ci              # tsc + vitest + build
cd frontend && npx playwright install chromium && npm run e2e     # PW_CHANNEL=msedge uses an installed Edge instead
```
The e2e run starts its own accounts API (port 8777) and dashboard (5180) on the throw-away database `researchmind_v21_e2e`; it starts no research and sends no email.

## Updating dependencies
`python scripts/bootstrap.py --relock` regenerates the lock files from `requirements*.txt`; then run the full test suite. Audit with `pip-audit -r requirements-dev.lock` and `npm audit` (CI does both weekly and on every push).
