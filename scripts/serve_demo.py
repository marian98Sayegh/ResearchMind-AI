"""Serve the FIXTURE demo API on loopback (default port 8766) against the separate demo database. Synthetic data only: no Ollama, no network, no cost.
A random token for the user 'demo' is generated at start and printed ONCE to this terminal; paste it into the dashboard. Nothing is stored."""
import argparse
import logging
import os
import secrets
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.api import create_app, token_hash  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.demo import DEMO_USER, demo_pipeline, seed_demo  # noqa: E402
from backend.researchmind.security import ApiConfig, bind_problem  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8766)
ap.add_argument("--db", default="researchmind_v21_demo", help="a fixture-demo database (name must start with researchmind_v21)")
a = ap.parse_args()
if (why := bind_problem("127.0.0.1", allow_nonlocal=False, tls=False)):
    sys.exit(why)
settings.load_env()
if not a.db.startswith("researchmind_v21") or a.db == "researchmind_v21":
    sys.exit("refusing: the demo server never uses the real research database")
ctl = Controller(settings.dsn(a.db))
seed_demo(ctl)
token = secrets.token_urlsafe(32)
config = ApiConfig.from_env({"RM_API_CORS_ORIGINS": os.environ.get("RM_API_CORS_ORIGINS", "http://localhost:5173")})
app = create_app(ctl, token_hashes={token_hash(token): DEMO_USER}, pipeline_factory=lambda: demo_pipeline(ctl), config=config, mode="fixture_demo")
print(f"FIXTURE DEMO API on http://127.0.0.1:{a.port}  (synthetic data)\nDemo token (shown once, demo database only): {token}", flush=True)
logging.basicConfig(level=logging.WARNING)
uvicorn.run(app, host="127.0.0.1", port=a.port, access_log=False, server_header=False)
