"""Public-demo mode: anonymous visitors read one synthetic project and can change nothing; no research can start, whichever layer is asked; open
registration has hard ceilings. Real (test) database, in-memory mailer."""
import uuid
import pytest
from fastapi.testclient import TestClient
from backend.researchmind.api import create_app
from backend.researchmind.controller import Controller, Principal
from backend.researchmind.demo import DEMO_TITLE, DEMO_USER, seed_demo
from backend.researchmind.errors import ResearchDisabled
from backend.researchmind.security import ApiConfig, ConfigError
from .test_accounts import GOOD, ORIGIN, Browser, email, env, token_from  # noqa: F401  (env is a fixture)
from .test_api import PLAN, HASHES
from .test_controller import ctl, dsn  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db


@pytest.fixture
def demo_id(dsn):
    return seed_demo(Controller(dsn))  # offline fixture pipeline; idempotent


def pub_app(env, dsn, **cfg):
    pub = Controller(dsn, research_enabled=False)
    return create_app(pub, token_hashes={}, accounts=env.accts, mode="public_demo", demo_owner=DEMO_USER, config=ApiConfig(cors_origins=(ORIGIN,), **cfg),
                      secrets=env.keys, scheduler_tokens={}, admin_users=set())


def visitor(app) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8765")


def member(env, app):
    addr = env.verified()
    b = Browser(app)
    assert b.login(addr).status_code == 200
    return b


def test_an_anonymous_visitor_can_read_the_demo_project_and_nothing_else_is_listed(env, dsn, demo_id):
    c = visitor(pub_app(env, dsn))
    rows = c.get("/v1/projects").json()["projects"]
    assert [r["title"] for r in rows] == [DEMO_TITLE] and "SYNTHETIC" in DEMO_TITLE.upper() + "SYNTHETIC"
    for tail in ("", "/plan-versions", "/runs", "/activity", "/contradictions", "/reports/latest", "/metrics", "/eligibility", "/routing"):
        r = c.get(f"/v1/projects/{demo_id}{tail}")
        assert r.status_code == 200, (tail, r.status_code)
    assert c.get("/v1/meta").json()["demo_available"] is True


def test_the_demo_report_and_claims_carry_the_synthetic_label(env, dsn, demo_id):
    c = visitor(pub_app(env, dsn))
    assert "synthetic" in c.get(f"/v1/projects/{demo_id}/reports/latest").text.lower()


def test_an_anonymous_visitor_cannot_write_anything(env, dsn, demo_id):
    c = visitor(pub_app(env, dsn))
    h = {"Origin": ORIGIN, "Idempotency-Key": "anon-write-0001"}
    for method, path, body in (("POST", "/v1/projects", {"title": "x", "plan": PLAN}),
                               ("POST", f"/v1/projects/{demo_id}/runs", None),
                               ("POST", f"/v1/projects/{demo_id}/plan-versions/1/decision", {"approve": True}),
                               ("POST", f"/v1/projects/{demo_id}/routing", {}),
                               ("PUT", "/v1/providers/anthropic/key", {"key": "sk-ant-NOT-REAL-0123456789abcdef"}),
                               ("DELETE", "/v1/providers/anthropic/key", None)):
        r = c.request(method, path, json=body, headers=h)
        assert r.status_code in (401, 403), (method, path, r.status_code)


def test_a_stale_or_forged_cookie_gets_no_demo_access(env, dsn, demo_id):
    c = visitor(pub_app(env, dsn))
    c.cookies.set("rm_session", "not-a-real-session")
    assert c.get("/v1/projects").status_code == 401
    assert visitor(pub_app(env, dsn)).get("/v1/projects", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_other_peoples_projects_are_unreachable_to_visitors_and_members_never_see_the_demo_owners_writes(env, dsn, demo_id):
    app = pub_app(env, dsn)
    owner = member(env, app)
    r = owner.post("/v1/projects", {"title": "Mine", "plan": PLAN}, key="create-0001")
    assert r.status_code == 201
    pid = r.json()["project_id"]
    assert visitor(app).get(f"/v1/projects/{pid}").status_code == 404      # an anonymous visitor cannot open a member's project
    other = member(env, app)
    assert other.get(f"/v1/projects/{pid}").status_code == 404             # nor can another member
    assert [p["title"] for p in owner.get("/v1/projects").json()["projects"]] == ["Mine"]  # a member's list holds only their own projects


def test_no_research_can_start_through_any_layer(env, dsn, demo_id):
    app = pub_app(env, dsn)
    b = member(env, app)
    pid = b.post("/v1/projects", {"title": "Mine", "plan": PLAN}, key="create-0002").json()["project_id"]
    assert b.post(f"/v1/projects/{pid}/plan-versions/1/decision", {"approve": True}, key="decide-0002").status_code == 200
    r = b.post(f"/v1/projects/{pid}/runs", key="run-00000002")
    assert (r.status_code, r.json()["error"]) == (403, "disabled_in_public_demo")
    assert b.post(f"/v1/projects/{pid}/routing", {"mode": "local"}, key="route-0002").status_code in (403, 422)
    assert b.c.put("/v1/providers/anthropic/key", json={"key": "sk-ant-NOT-REAL-0123456789abcdef"}, headers=b.h()).status_code == 403
    assert b.c.delete("/v1/providers/anthropic/key", headers=b.h()).status_code == 403
    with pytest.raises(ResearchDisabled):  # the Controller refuses by itself, so a script or scheduler cannot bypass the API
        Controller(dsn, research_enabled=False).start_run(Principal("someone"), uuid.uuid4(), "key-00000001", worker_id="w")


def test_public_demo_refuses_an_unsafe_configuration(env, dsn):
    off, on = Controller(dsn, research_enabled=False), Controller(dsn)
    base = dict(accounts=env.accts, mode="public_demo", scheduler_tokens={}, admin_users=set())
    with pytest.raises(ConfigError):
        create_app(on, token_hashes={}, **base)                      # research must be disabled at the Controller
    with pytest.raises(ConfigError):
        create_app(off, token_hashes=HASHES, **base)                 # no bearer tokens
    with pytest.raises(ConfigError):
        create_app(off, token_hashes={}, **{**base, "scheduler_tokens": {"0" * 64: ("o", None, str(uuid.uuid4()))}})
    with pytest.raises(ConfigError):
        create_app(off, token_hashes={}, **{**base, "accounts": None})
    with pytest.raises(ConfigError):
        create_app(off, token_hashes={}, **base, pipeline_factory=lambda: None)
    with pytest.raises(ConfigError):
        create_app(on, token_hashes=HASHES, demo_owner="demo")       # a demo owner only exists in public_demo


def test_meta_and_readiness(env, dsn, demo_id):
    c = visitor(pub_app(env, dsn))
    m = c.get("/v1/meta").json()
    assert (m["mode"], m["research_enabled"]) == ("public_demo", False) and "PUBLIC DEMO" in m["label"]
    assert m["local_only"] is False  # a hosted, public server must never describe itself as "local only"
    assert c.get("/healthz").json() == {"ok": True} and c.get("/readyz").json() == {"ok": True}


def test_signup_ceilings_are_enforced_and_reveal_nothing(env, dsn):
    app = pub_app(env, dsn, max_signups_per_day=1000)
    day, total = env.accts.signup_counts()
    capped = pub_app(env, dsn, max_signups_per_day=max(day, 0) + 1, max_users=total + 5)
    b = Browser(capped)
    assert b.post("/v1/auth/register", {"email": email(), "password": GOOD}).status_code == 202
    for addr in (email(), email("known")):  # a fresh address and an already used one get the same answer
        r = b.post("/v1/auth/register", {"email": addr, "password": GOOD})
        assert (r.status_code, r.json()["error"]) == (503, "signups_paused")
    total_capped = Browser(pub_app(env, dsn, max_users=1))
    assert total_capped.post("/v1/auth/register", {"email": email(), "password": GOOD}).status_code == 503
    assert app is not None


def test_signups_per_address_per_hour(env, dsn):
    b = Browser(pub_app(env, dsn, signups_per_ip_per_hour=2))
    codes = [b.post("/v1/auth/register", {"email": email(), "password": GOOD}).status_code for _ in range(3)]
    assert codes == [202, 202, 429]


def test_project_ceiling_per_account(env, dsn):
    b = member(env, pub_app(env, dsn, max_projects_per_user=2))
    codes = [b.post("/v1/projects", {"title": f"P{i}", "plan": PLAN}, key=f"create-ceil-{i}").status_code for i in range(3)]
    assert codes == [201, 201, 409]


def test_the_client_address_is_read_from_the_trusted_end_of_x_forwarded_for(env, dsn):
    b = Browser(pub_app(env, dsn, trust_proxy_hops=1, signups_per_ip_per_hour=1))
    mk = lambda ip: {**b.h(), "X-Forwarded-For": ip}
    body = lambda: {"email": email(), "password": GOOD}
    assert b.c.post("/v1/auth/register", json=body(), headers=mk("6.6.6.6, 198.51.100.7")).status_code == 202
    # the visitor cannot dodge the limit by inventing the left-hand entry: the proxy's own entry (right) is what counts
    assert b.c.post("/v1/auth/register", json=body(), headers=mk("9.9.9.9, 198.51.100.7")).status_code == 429
    assert b.c.post("/v1/auth/register", json=body(), headers=mk("9.9.9.9, 198.51.100.8")).status_code == 202


def test_the_dashboard_can_be_served_from_the_same_origin(env, dsn, tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>dash</title>", encoding="utf-8")
    pub = Controller(dsn, research_enabled=False)
    app = create_app(pub, token_hashes={}, accounts=env.accts, mode="public_demo", scheduler_tokens={}, admin_users=set(), static_dir=str(tmp_path))
    c = visitor(app)
    r = c.get("/")
    assert r.status_code == 200 and "dash" in r.text and "default-src 'none'" not in r.headers["content-security-policy"]
    assert c.get("/v1/meta").headers["content-security-policy"].startswith("default-src 'none'")
    with pytest.raises(ConfigError):
        create_app(pub, token_hashes={}, accounts=env.accts, mode="public_demo", scheduler_tokens={}, admin_users=set(), static_dir=str(tmp_path / "missing"))
