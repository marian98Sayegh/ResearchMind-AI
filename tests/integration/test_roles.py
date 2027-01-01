"""The two API roles of scripts/serve_api.py, started as real processes: the browser-facing API never honours bearer tokens; the n8n-facing API has no
accounts, no cookies, no CORS and no general tokens, and a scheduler token reaches scheduling calls for its own project only."""
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
import httpx
import pytest
from backend.researchmind.api import token_hash
from .test_controller import ctl, dsn  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[2]
GENERAL, SCHED = "g" * 40, "s" * 40
PID = str(uuid.uuid4())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def servers(test_db, tmp_path):
    env = {**os.environ, "RM_DB_NAME": test_db, "RM_MAILBOX_DIR": str(tmp_path), "RM_API_TOKEN_HASHES": f"alice:{token_hash(GENERAL)}",
           "RM_API_SCHEDULER_TOKENS": f"alice:{token_hash(SCHED)}:{PID}", "RM_API_ALLOWED_HOSTS": "127.0.0.1,localhost,host.docker.internal",
           "RM_API_CORS_ORIGINS": "http://localhost:5173"}
    procs, ports = [], {}
    for role in ("accounts", "scheduler"):
        ports[role] = free_port()
        procs.append(subprocess.Popen([sys.executable, str(ROOT / "scripts" / "serve_api.py"), "--role", role, "--port", str(ports[role])], env=env, cwd=ROOT,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    try:
        for role, port in ports.items():
            for _ in range(60):
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.5)
            else:
                pytest.fail(f"{role} API did not start")
        yield {r: f"http://127.0.0.1:{p}" for r, p in ports.items()}
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(10)


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


def test_the_browser_api_ignores_every_bearer_token_and_refuses_the_docker_host_name(servers):
    base = servers["accounts"]
    assert httpx.get(f"{base}/v1/auth/session").json()["authenticated"] is False
    for tok in (GENERAL, SCHED):
        assert httpx.get(f"{base}/v1/projects", headers=bearer(tok)).status_code == 401
        assert httpx.get(f"{base}/v1/projects/{PID}/eligibility", headers=bearer(tok)).status_code == 401
    assert httpx.get(f"{base}/v1/meta", headers={"Host": "host.docker.internal:8765"}).status_code == 400


def test_the_scheduler_api_has_no_accounts_cookies_cors_or_general_tokens(servers):
    base = servers["scheduler"]
    assert httpx.get(f"{base}/v1/projects", headers=bearer(GENERAL)).status_code == 401  # a general token is not honoured here
    assert httpx.get(f"{base}/v1/projects", headers=bearer(SCHED)).status_code == 403  # scheduler token: its own project's scheduling calls only
    assert httpx.get(f"{base}/v1/projects", cookies={"rm_session": "x" * 40}).status_code == 401
    assert httpx.get(f"{base}/v1/projects/{PID}/eligibility", headers=bearer(SCHED)).status_code not in (401, 403)
    other = uuid.uuid4()
    assert httpx.get(f"{base}/v1/projects/{other}/eligibility", headers=bearer(SCHED)).status_code == 403
    assert httpx.get(f"{base}/v1/provider-keys", headers=bearer(SCHED)).status_code in (403, 404)
    r = httpx.post(f"{base}/v1/auth/register", json={"email": "a@example.test", "password": "correct horse battery staple 42"}, headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 503 and "accounts_disabled" in r.text
    assert "access-control-allow-origin" not in httpx.get(f"{base}/healthz", headers={"Origin": "http://localhost:5173"}).headers
