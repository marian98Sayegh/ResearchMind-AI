"""Backend <-> dashboard integration test. OFFLINE and free: a throwaway database on the isolated server (port 5433) is migrated and seeded with the
labeled FIXTURE demo, the real API is served on a random loopback port in fixture_demo mode, and the dashboard's own TypeScript client and React app
(vitest) are run against it. The database is dropped afterwards. Tokens are random and never printed.

    python scripts/test_dashboard_integration.py     # needs `npm install` in frontend/ first
"""
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import httpx  # noqa: E402
import psycopg  # noqa: E402
import uvicorn  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.api import create_app, token_hash  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.demo import DEMO_USER, demo_pipeline, seed_demo  # noqa: E402
from backend.researchmind.migrate import apply_migrations  # noqa: E402
from backend.researchmind.security import ApiConfig  # noqa: E402

FRONTEND = ROOT / "frontend"


def main() -> int:
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx or not (FRONTEND / "node_modules").is_dir():
        print("frontend dependencies missing: run `npm install` in frontend/ first")
        return 3
    settings.load_env()
    name = f"rm_dash_{uuid.uuid4().hex[:10]}"
    try:
        admin = psycopg.connect(settings.dsn("postgres"), autocommit=True)
    except Exception as e:  # noqa: BLE001
        print(f"database not reachable on port 5433 ({type(e).__name__}); start it with: docker compose up -d db")
        return 2
    server = None
    try:
        admin.execute(f'CREATE DATABASE "{name}"')
        with psycopg.connect(settings.dsn(name), autocommit=True) as conn:
            apply_migrations(conn)
        ctl = Controller(settings.dsn(name))
        seed_demo(ctl)
        import secrets
        token = secrets.token_urlsafe(32)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = create_app(ctl, token_hashes={token_hash(token): DEMO_USER}, pipeline_factory=lambda: demo_pipeline(ctl),
                         config=ApiConfig.from_env({"RM_API_CORS_ORIGINS": "http://localhost:5173"}), mode="fixture_demo")
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
        threading.Thread(target=server.run, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            print("API did not start")
            return 1
        env = {**os.environ, "RM_LIVE_API": base, "RM_LIVE_TOKEN": token}
        r = subprocess.run([npx, "vitest", "run", "src/test/live.test.tsx"], cwd=FRONTEND, env=env, timeout=300)
        return r.returncode
    finally:
        if server:
            server.should_exit = True
            time.sleep(0.5)
        try:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            admin.close()


if __name__ == "__main__":
    sys.exit(main())
