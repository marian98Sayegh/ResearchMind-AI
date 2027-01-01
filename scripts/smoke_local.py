"""Reproducible local smoke test of the whole API over real HTTP on loopback. OFFLINE: the research pipeline is the fixture one (no Ollama, no network,
no cost). It creates a throwaway database on the isolated server (port 5433), serves the API on 127.0.0.1 (random free port), walks the dashboard/n8n
flow, checks the security rules, then drops the database. Nothing is written to disk except an optional temporary TLS certificate.

    python scripts/smoke_local.py            # plain HTTP on loopback
    python scripts/smoke_local.py --tls      # also over HTTPS with a throwaway self-signed certificate (needs the openssl CLI)

Exit code 0 only if every check passed. Tokens are random, kept in memory and never printed."""
import argparse
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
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
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource  # noqa: E402
from backend.researchmind.api import create_app, token_hash  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.migrate import apply_migrations  # noqa: E402
from backend.researchmind.pipeline import Pipeline  # noqa: E402
from backend.researchmind.security import ApiConfig  # noqa: E402

PLAN = dict(question="multi-agent debate decision accuracy", scope="abstracts only", approved_sources=["openalex"], allow_preprints=True, target_papers=10,
            daily_cap=5, max_search_attempts=3, max_debate_rounds=2, budget_microusd=0, timezone="UTC", report_language="en", stopping_criteria=["target reached"])
DASHBOARD = "http://localhost:5173"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), "" if ok else detail))
    print(f"  [{'ok' if ok else 'FAIL'}] {name}{'' if ok else '  -> ' + detail}")
    return bool(ok)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_cert(directory: Path) -> tuple[Path, Path]:
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
    return cert, key


def walk(base: str, verify, tok_a: str, tok_b: str, tls: bool) -> None:
    H = lambda tok=tok_a, key=None: {"Authorization": f"Bearer {tok}"} | ({"Idempotency-Key": key} if key else {})
    with httpx.Client(base_url=base, verify=verify, timeout=30) as c:
        check("liveness needs no token", c.get("/healthz").json() == {"ok": True})
        check("no token -> 401", c.get("/v1/projects/" + str(uuid.uuid4())).status_code == 401)
        for hdr in ("x-content-type-options", "content-security-policy", "x-frame-options", "cache-control"):
            check(f"security header {hdr}", hdr in c.get("/healthz").headers)
        check("HSTS only with TLS", ("strict-transport-security" in c.get("/healthz").headers) == tls)
        check("unknown Host header refused", c.get("/v1/meta", headers={"Host": "evil.example"}).status_code == 400)
        check("no CORS for a stranger origin", "access-control-allow-origin" not in c.get("/healthz", headers={"Origin": "https://evil.example"}).headers)
        pre = c.options("/v1/projects", headers={"Origin": DASHBOARD, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,idempotency-key"})
        check("CORS preflight works for the configured dashboard origin", pre.status_code == 200 and pre.headers.get("access-control-allow-origin") == DASHBOARD)
        check("project creation refuses a non-free source", c.post("/v1/projects", json={"title": "x", "plan": PLAN | {"approved_sources": ["pubmed"]}}, headers=H(key="smoke-src-" + uuid.uuid4().hex)).status_code == 400)
        key = "smoke-create-" + uuid.uuid4().hex
        r = c.post("/v1/projects", json={"title": "smoke", "plan": PLAN}, headers=H(key=key))
        pid = r.json().get("project_id", "")
        check("create project -> 201", r.status_code == 201, r.text)
        check("same Idempotency-Key replays the same project", c.post("/v1/projects", json={"title": "smoke", "plan": PLAN}, headers=H(key=key)).json().get("project_id") == pid)
        check("same key, different body -> 409", c.post("/v1/projects", json={"title": "other", "plan": PLAN}, headers=H(key=key)).status_code == 409)
        check("another user sees 404", c.get(f"/v1/projects/{pid}", headers=H(tok_b)).status_code == 404)
        check("run before approval -> 409", c.post(f"/v1/projects/{pid}/runs", headers=H(key="smoke-early-" + uuid.uuid4().hex)).status_code == 409)
        check("approve plan", c.post(f"/v1/projects/{pid}/plan-versions/1/decision", json={"approve": True}, headers=H(key="smoke-approve-" + uuid.uuid4().hex)).status_code == 200)
        rk = "smoke-run-" + uuid.uuid4().hex
        r = c.post(f"/v1/projects/{pid}/runs", headers=H(key=rk))
        run_id = r.json().get("run_id", "")
        check("start run -> 202 (asynchronous)", r.status_code == 202, r.text)
        status, deadline = "running", time.monotonic() + 120
        while status in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.3)
            status = c.get(f"/v1/projects/{pid}/runs/{run_id}", headers=H()).json().get("status", "?")
        check("run finished", status in ("committed", "partial"), status)
        again = c.post(f"/v1/projects/{pid}/runs", headers=H(key=rk))
        check("retrying the run request returns the same run (no second run)", again.status_code == 200 and again.json().get("run_id") == run_id)
        rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=H()).json()
        check("report has cited statements", any(s.get("citations") for s in rep.get("statements", [])))
        check("report carries the limitations", any("Full-text" in d for d in rep.get("disclosures", [])) and any("uncalibrated" in d for d in rep.get("disclosures", [])))
        m = c.get(f"/v1/projects/{pid}/metrics", headers=H()).json()
        check("metrics: provider cost is 0", m.get("usage", {}).get("actual_microusd") == 0)
        check("metrics: no proven-replication wording", "independent_replication" not in str(m.get("relations")))
        # last: this deliberately gets this client's address locked out
        for i in range(6):
            c.get(f"/v1/projects/{pid}", headers={"Authorization": f"Bearer wrong-{i}"})
        locked = c.get(f"/v1/projects/{pid}", headers=H())
        check("repeated bad tokens lock the address out (even for a valid token)", locked.status_code == 429 and "retry-after" in locked.headers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tls", action="store_true", help="also run over HTTPS (needs the openssl CLI)")
    args = ap.parse_args()
    settings.load_env()
    name = f"rm_smoke_{uuid.uuid4().hex[:10]}"
    try:
        admin = psycopg.connect(settings.dsn("postgres"), autocommit=True)
    except Exception as e:  # noqa: BLE001
        print(f"database not reachable on port 5433 ({type(e).__name__}); start it with: docker compose up -d db")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="rm_smoke_"))
    try:
        admin.execute(f'CREATE DATABASE "{name}"')
        with psycopg.connect(settings.dsn(name), autocommit=True) as conn:
            apply_migrations(conn)
        ctl = Controller(settings.dsn(name))
        tok_a, tok_b = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        modes = [False] + ([True] if args.tls else [])
        for tls in modes:
            print(f"== {'HTTPS' if tls else 'HTTP'} on loopback ==")
            kw = {}
            if tls:
                if not shutil.which("openssl"):
                    check("openssl CLI available for the TLS check", False, "install openssl or omit --tls")
                    continue
                cert, key = make_cert(tmp)
                kw = dict(ssl_certfile=str(cert), ssl_keyfile=str(key))
            app = create_app(ctl, token_hashes={token_hash(tok_a): "alice", token_hash(tok_b): "bob"},
                             pipeline_factory=lambda: Pipeline(ctl, FixtureSource(as_source="openalex"), FixtureModel(price_microusd=0),
                                                               estimates={"analysis": 0, "verification": 0, "synthesis": 0}),
                             config=ApiConfig(cors_origins=(DASHBOARD,), auth_max_failures=5, hsts=tls, rate_ip_per_min=1000))
            port = free_port()
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False, server_header=False, **kw))
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            t0 = time.monotonic()
            while not server.started and time.monotonic() - t0 < 15:
                time.sleep(0.05)
            if not check("server started on 127.0.0.1 only", server.started):
                continue
            try:
                walk(f"{'https' if tls else 'http'}://127.0.0.1:{port}", str(tmp / "cert.pem") if tls else True, tok_a, tok_b, tls)
            finally:
                server.should_exit = True
                thread.join(10)
                app.state.executor.wait_idle(30)
            tok_a, tok_b = secrets.token_urlsafe(32), secrets.token_urlsafe(32)  # fresh tokens (and a fresh lockout record) for the next mode
    finally:
        try:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            admin.close()
            shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed" + ("" if not failed else f"; FAILED: {', '.join(n for n, _, _ in failed)}"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
