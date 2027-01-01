"""Stage 10: API hardening end to end (rate limits, lockout, Host and CORS rules, headers, body limits, token expiry). Time is injected, so nothing sleeps."""
from datetime import datetime, timedelta, timezone
import pytest
from backend.researchmind.api import RunExecutor, create_app, token_hash
from backend.researchmind.security import ApiConfig, ConfigError
from .test_api import HASHES, PLAN, TOK_A, TOK_B, approve, auth, client, make_project
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db


class Clock:
    t = 5000.0

    def __call__(self):
        return self.t


class Instant:
    """Pipeline stub that finishes at once, so run-start limits can be exercised."""
    def __init__(self, ctl):
        self.ctl = ctl

    def execute(self, who, project_id, start):
        self.ctl.commit_run(start.handle, "committed", {}, {"stage": "research"})


def app_with(ctl, clock=None, hashes=HASHES, **cfg):
    return create_app(ctl, token_hashes=hashes, pipeline_factory=lambda: Instant(ctl), config=ApiConfig(**cfg), clock=clock)


# ---------------------------------------------------------------- headers and transport
def test_every_response_carries_the_security_headers_and_hsts_only_when_tls_is_configured(ctl):
    c = client(app_with(ctl))
    for r in (c.get("/healthz"), c.get("/v1/projects/00000000-0000-4000-8000-000000000000"), c.get("/nope")):  # success, 401, 404
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
        assert r.headers["cache-control"] == "no-store" and "default-src 'none'" in r.headers["content-security-policy"]
        assert r.headers["referrer-policy"] == "no-referrer" and "strict-transport-security" not in r.headers and r.headers["x-request-id"]
    assert "max-age" in client(app_with(ctl, hsts=True)).get("/healthz").headers["strict-transport-security"]


def test_an_unknown_host_header_is_refused_dns_rebinding_defence(ctl):
    c = client(app_with(ctl))
    for path in ("/v1/meta", "/readyz", "/v1/projects"):
        r = c.get(path, headers={"Host": "evil.example"})
        assert (r.status_code, r.json()) == (400, {"error": "invalid_host"}) and r.headers["x-content-type-options"] == "nosniff", path
    assert c.post("/healthz", headers={"Host": "evil.example"}).status_code == 400  # only GET/HEAD of the liveness path is exempt
    assert client(app_with(ctl, allowed_hosts=("127.0.0.1", "api.internal"))).get("/v1/meta", headers={"Host": "api.internal:8765"}).status_code == 200


def test_the_liveness_probe_answers_whatever_host_a_platform_probe_sends_and_reveals_nothing(ctl):
    """Render's probe (and the container's own HEALTHCHECK on 127.0.0.1) may not use a name on the allow-list. Only /healthz is exempt; it returns a constant."""
    c = client(app_with(ctl, allowed_hosts=("api.internal",)))
    for host in ("evil.example", "10.1.2.3:10000", "127.0.0.1:10000", "api.internal"):
        r = c.get("/healthz", headers={"Host": host})
        assert (r.status_code, r.json()) == (200, {"ok": True}) and r.headers["x-content-type-options"] == "nosniff", host
    assert c.head("/healthz", headers={"Host": "evil.example"}).status_code in (200, 405)
    assert c.get("/healthz/", headers={"Host": "evil.example"}).status_code == 400  # no look-alike paths


# ---------------------------------------------------------------- CORS
def test_by_default_no_origin_gets_any_cors_permission(ctl):
    c = client(app_with(ctl))
    r = c.get("/healthz", headers={"Origin": "https://evil.example"})
    assert not [h for h in r.headers if h.startswith("access-control-")]
    pre = c.options("/v1/projects", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in pre.headers


def test_only_listed_origins_are_allowed_without_credentials_and_with_a_narrow_surface(ctl):
    c = client(app_with(ctl, cors_origins=("http://localhost:5173",)))
    ok = c.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:5173" and "access-control-allow-credentials" not in ok.headers
    assert "access-control-allow-origin" not in c.get("/healthz", headers={"Origin": "https://evil.example"}).headers
    pre = c.options("/v1/projects", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Headers": "authorization,idempotency-key,content-type"})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == "http://localhost:5173"   # preflight needs no token
    assert set(pre.headers["access-control-allow-methods"].replace(" ", "").split(",")) == {"GET", "POST", "PUT", "DELETE"}  # PUT/DELETE: provider keys (Stage 14)
    bad = c.options("/v1/projects", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "PATCH"})
    assert bad.status_code == 400
    err = c.get("/v1/projects/00000000-0000-4000-8000-000000000000", headers={"Origin": "http://localhost:5173"})   # errors stay readable by the dashboard
    assert err.status_code == 401 and err.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_a_wildcard_cors_configuration_cannot_even_be_built():
    for bad in ("*", "null", "http://dashboard.example"):
        with pytest.raises(ConfigError):
            ApiConfig.from_env({"RM_API_CORS_ORIGINS": bad})


# ---------------------------------------------------------------- rate limiting
def test_the_per_address_limit_returns_429_with_retry_after_then_recovers(ctl):
    clock = Clock()
    c = client(app_with(ctl, clock, rate_ip_per_min=5))
    assert [c.get("/healthz").status_code for _ in range(5)] == [200] * 5
    r = c.get("/healthz")
    assert (r.status_code, r.json()) == (429, {"error": "rate_limited"}) and int(r.headers["retry-after"]) >= 1
    clock.t += 30
    assert c.get("/healthz").status_code == 200


def test_the_per_user_limit_isolates_users(ctl):
    c = client(app_with(ctl, Clock(), rate_user_per_min=3, rate_ip_per_min=1000))
    ghost = "/v1/projects/00000000-0000-4000-8000-000000000000"
    assert [c.get(ghost, headers=auth(TOK_A)).status_code for _ in range(3)] == [404] * 3
    limited = c.get(ghost, headers=auth(TOK_A))
    assert limited.status_code == 429 and "retry-after" in limited.headers
    assert c.get(ghost, headers=auth(TOK_B)).status_code == 404      # another user is unaffected


def test_starting_runs_has_its_own_tighter_limit(ctl):
    app = app_with(ctl, Clock(), rate_runs_per_min=1)
    c = client(app)
    p1, p2 = make_project(c), make_project(c)
    approve(c, p1), approve(c, p2)
    first = c.post(f"/v1/projects/{p1}/runs", headers=auth(key="run-" + p1))
    assert first.status_code == 202 and app.state.executor.wait_idle(30)
    second = c.post(f"/v1/projects/{p2}/runs", headers=auth(key="run-" + p2))
    assert second.status_code == 429 and q(app.state.dsn, "SELECT count(*) AS n FROM runs WHERE project_id = %s", (p2,))[0]["n"] == 0


# ---------------------------------------------------------------- unauthorized access
def test_repeated_bad_tokens_lock_the_address_out_even_for_a_valid_token(ctl):
    clock = Clock()
    c = client(app_with(ctl, clock, auth_max_failures=3, rate_ip_per_min=1000))
    ghost = "/v1/projects/00000000-0000-4000-8000-000000000000"
    assert [c.get(ghost, headers={"Authorization": f"Bearer guess-{i}"}).status_code for i in range(3)] == [401] * 3
    locked = c.get(ghost, headers=auth(TOK_A))                      # the right token, but the address is locked out
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0
    clock.t += 301
    assert c.get(ghost, headers=auth(TOK_A)).status_code == 404     # lockout over: authenticated again (404 = no such project)


def test_a_good_login_in_between_resets_the_failure_count(ctl):
    c = client(app_with(ctl, Clock(), auth_max_failures=3, rate_ip_per_min=1000))
    ghost = "/v1/projects/00000000-0000-4000-8000-000000000000"
    for _ in range(2):
        c.get(ghost, headers={"Authorization": "Bearer wrong"})
    assert c.get(ghost, headers=auth(TOK_A)).status_code == 404
    for _ in range(2):
        c.get(ghost, headers={"Authorization": "Bearer wrong"})
    assert c.get(ghost, headers=auth(TOK_A)).status_code == 404


def test_an_expired_token_is_refused_and_a_not_yet_expired_one_works(ctl):
    today = datetime.now(timezone.utc).date()  # the API compares against the UTC date; date.today() is the local date and differs for hours every day
    yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)
    c = client(app_with(ctl, hashes={token_hash("expired-token-" + "e" * 30): ("alice", yesterday), token_hash(TOK_A): ("alice", tomorrow)}))
    ghost = "/v1/projects/00000000-0000-4000-8000-000000000000"
    assert c.get(ghost, headers=auth("expired-token-" + "e" * 30)).status_code == 401
    assert c.get(ghost, headers=auth(TOK_A)).status_code == 404


def test_a_streamed_body_without_a_content_length_cannot_exceed_the_size_limit(ctl):
    c = client(app_with(ctl))

    def chunks():
        for _ in range(40):
            yield b"x" * 4096
    r = c.post("/v1/projects", content=chunks(), headers=auth(key="chunked-key-0001") | {"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json() == {"error": "request_too_large"}


def test_rate_limit_and_lockout_responses_leak_nothing(ctl, caplog):
    import logging
    c = client(app_with(ctl, Clock(), auth_max_failures=1, rate_ip_per_min=1000))
    with caplog.at_level(logging.DEBUG):
        c.get("/v1/projects/00000000-0000-4000-8000-000000000000", headers={"Authorization": "Bearer super-secret-guess"})
        r = c.get("/v1/projects/00000000-0000-4000-8000-000000000000", headers={"Authorization": f"Bearer {TOK_A}"})
    assert r.status_code == 429 and "super-secret-guess" not in caplog.text + r.text and TOK_A not in caplog.text + r.text


# ---------------------------------------------------------------- scripts
def test_the_server_script_refuses_public_and_wildcard_binds_before_touching_anything():
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "scripts" / "serve_api.py"
    for host in ("0.0.0.0", "::", "8.8.8.8"):
        r = subprocess.run([sys.executable, str(script), "--host", host, "--allow-nonlocal", "--tls-certfile", "x", "--tls-keyfile", "y"], capture_output=True, text=True, timeout=60)
        assert r.returncode != 0 and "refusing to bind" in r.stderr + r.stdout, host
    r = subprocess.run([sys.executable, str(script), "--host", "192.168.1.20"], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "local-only" in r.stderr + r.stdout


def test_the_local_smoke_test_passes_end_to_end_over_http_and_https():
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "scripts" / "smoke_local.py"
    r = subprocess.run([sys.executable, str(script)] + (["--tls"] if shutil.which("openssl") else []), capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-1000:]
    assert "checks passed" in r.stdout and "FAIL" not in r.stdout
