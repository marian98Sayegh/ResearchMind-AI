"""Run the local API in one of two roles: --role accounts (browser dashboard, cookie sessions only, port 8767) or --role scheduler (n8n, project-scoped
scheduler bearer tokens only, port 8765). Binds to loopback by default. A non-loopback bind needs --allow-nonlocal AND TLS, must be a private address, and wildcard
or public addresses are always refused. Reads RM_API_TOKEN_HASHES, the database settings and the RM_API_* hardening options from the environment/.env.
Logs method, path and status only."""
import argparse
import logging
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind import mailer as mail  # noqa: E402
from backend.researchmind.accounts import Accounts, make_hasher  # noqa: E402
from backend.researchmind.api import create_app, parse_token_hashes  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.security import ApiConfig, ConfigError, bind_problem  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--role", choices=("accounts", "scheduler"), default="accounts")
ap.add_argument("--port", type=int, default=None, help="default 8767 for accounts, 8765 for scheduler")
ap.add_argument("--allow-nonlocal", action="store_true", help="private-network bind; requires TLS")
ap.add_argument("--tls-certfile")
ap.add_argument("--tls-keyfile")
a = ap.parse_args()
a.port = a.port or (8767 if a.role == "accounts" else 8765)
tls = bool(a.tls_certfile and a.tls_keyfile)
if bool(a.tls_certfile) != bool(a.tls_keyfile):
    sys.exit("give both --tls-certfile and --tls-keyfile")
if (why := bind_problem(a.host, allow_nonlocal=a.allow_nonlocal, tls=tls)):
    sys.exit(f"refusing to bind {a.host}: {why}")
settings.load_env()
if a.role == "accounts":  # the browser-facing API never honours bearer tokens and never answers to a non-loopback host name
    os.environ["RM_API_ALLOWED_HOSTS"], os.environ["RM_API_SCHEDULER_TOKENS"], os.environ["RM_API_TOKEN_HASHES"] = "127.0.0.1,localhost", "", ""
else:  # the n8n-facing API has no accounts, no cookies and no cross-origin access
    os.environ["RM_API_CORS_ORIGINS"], os.environ["RM_API_TOKEN_HASHES"] = "", ""
try:
    config = ApiConfig.from_env(os.environ, hsts=tls)
except (ConfigError, ValueError) as e:
    sys.exit(f"invalid API configuration: {e}")
hashes = parse_token_hashes(os.environ.get("RM_API_TOKEN_HASHES"))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
dsn = settings.dsn(os.environ.get("RM_DB_NAME", "researchmind_v21"))
accounts = None
if a.role == "accounts":
    try:
        mailer = mail.from_env(os.environ)
        accounts = Accounts(dsn, mailer, app_url=mail.app_base_url(os.environ), hasher=make_hasher(os.environ))
    except (mail.MailConfigError, ValueError) as e:
        sys.exit(f"invalid account/mail configuration: {e}")
    print(f"role=accounts; accounts enabled; e-mail mode: {accounts.mailer.mode}" + ("  (SIMULATED: nothing is sent; read it with scripts/dev_mailbox.py)" if accounts.mailer.mode == "local_test" else ""))
if a.role == "scheduler" and not os.environ.get("RM_API_SCHEDULER_TOKENS"):
    sys.exit("no scheduler tokens: set RM_API_SCHEDULER_TOKENS (see docs/SCHEDULING.md)")
try:
    app = create_app(Controller(dsn), token_hashes=hashes, config=config, accounts=accounts)
except ConfigError as e:
    sys.exit(f"invalid API configuration: {e}")
uvicorn.run(app, host=a.host, port=a.port, access_log=False, server_header=False, ssl_certfile=a.tls_certfile, ssl_keyfile=a.tls_keyfile)
