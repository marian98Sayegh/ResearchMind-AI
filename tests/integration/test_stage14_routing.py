"""Stage 14: Local / Cloud / Hybrid model routing. MOCKS ONLY: fixture models, fake transports and a temp secret file. No network, no Ollama,
no paid API, no real key. Covers: local default, per-agent models, explicit paid approval tied to plan and budget, key storage, no fallback,
cache keys and token/cost accounting per agent, and budget enforcement."""
import json
import os
import uuid
import pytest
from pydantic import ValidationError
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource
from backend.researchmind.adapters.llm import LLMProvider
from backend.researchmind.api import create_app
from backend.researchmind.contracts import Agent
from backend.researchmind.controller import Principal
from backend.researchmind.pipeline import Pipeline
from backend.researchmind.ports import ProviderTimeout
from backend.researchmind.routing import (Assignment, ProviderKeyMissing, RoutingConfig, RoutingRefused, SecretStore, assert_routed_plan,
                                          build_routed_pipeline, default_config)
from .test_api import HASHES, PLAN, TOK_A, TOK_B, approve, auth, client, make_project
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db
KEY = "sk-test-NOT-A-REAL-KEY-0123456789abcdef"
PAID_PLAN = PLAN | {"budget_microusd": 1_000_000, "max_concurrency": 1, "timezone": "UTC"}
A = lambda **k: {"provider": "ollama", "model_id": "local-a", **k}
PAID = {"provider": "anthropic", "model_id": "paid-model-1", "price_in_microusd_per_mtok": 1_000_000, "price_out_microusd_per_mtok": 5_000_000, "max_output_tokens": 1000}
HYBRID = {"mode": "hybrid", "assignments": {"analysis": A(), "verification": A(model_id="local-v"), "synthesis": PAID}}
CLOUD = {"mode": "cloud", "assignments": {a: PAID for a in ("analysis", "verification", "synthesis")}}
PAID_CALL = 13_000  # worst-case reservation for one PAID call: 8000 in x $1/Mtok + 1000 out x $5/Mtok, in micro-USD


class Tagged(FixtureModel):
    """A fixture model that names itself like a routed provider and counts its calls."""
    def __init__(self, model_id, price=0, **kw):
        super().__init__(price_microusd=price, **kw)
        self.model_id = model_id


def routed_pipeline(ctl, cfg: RoutingConfig, paid_fail=None):
    models = {a: Tagged(x.model_id, price=4000 if x.paid else 0, fail=paid_fail if x.paid else None) for a, x in cfg.assignments.items()}
    est = {a: x.per_call_microusd() for a, x in cfg.assignments.items()}
    return Pipeline(ctl, FixtureSource(as_source="openalex"), models["analysis"], models=models, estimates=est,
                    plan_guard=lambda plan: assert_routed_plan(plan, cfg)), models


def store(tmp_path):
    return SecretStore(tmp_path / "keys.json", env={})


def app_for(ctl, tmp_path, built, admin=("alice",)):
    def builder(cfg):
        pipe, models = routed_pipeline(ctl, cfg)
        built.append(models)
        return pipe
    keys = store(tmp_path)
    return client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: pytest.fail("the default local pipeline must not be used"),
                             secrets=keys, routed_builder=builder, admin_users=set(admin))), keys


def propose(c, pid, body, key=None):
    r = c.post(f"/v1/projects/{pid}/routing", json=body, headers=auth(key=key or "route-" + uuid.uuid4().hex))
    assert r.status_code == 201, r.text
    return r.json()["version"]


def decide(c, pid, v, **body):
    return c.post(f"/v1/projects/{pid}/routing/{v}/decision", json={"approve": True, **body}, headers=auth(key="decide-" + uuid.uuid4().hex))


# ---------------------------------------------------------------- configuration rules
def test_local_is_the_default_and_free():
    d = default_config({})
    assert d.mode == "local" and not d.paid and set(d.assignments) == {"analysis", "verification", "synthesis"}
    assert all(a.provider == "ollama" and a.per_call_microusd() == 0 and a.price_in_microusd_per_mtok == 0 for a in d.assignments.values())


def test_invalid_routing_is_rejected_by_the_contract():
    ok = lambda **k: RoutingConfig(**({"mode": "hybrid", "assignments": HYBRID["assignments"]} | k))
    ok()
    with pytest.raises(ValidationError):
        ok(mode="local")  # mode does not match the assignments
    with pytest.raises(ValidationError):
        RoutingConfig(mode="cloud", assignments=HYBRID["assignments"])
    with pytest.raises(ValidationError):
        RoutingConfig(mode="hybrid", assignments={"analysis": A()})  # every model-backed agent must be assigned
    with pytest.raises(ValidationError):
        Assignment(provider="anthropic", model_id="paid-model-1")  # a paid provider needs prices, which are never guessed
    with pytest.raises(ValidationError):
        Assignment(provider="ollama", model_id="local-a", price_in_microusd_per_mtok=5)  # local is free
    with pytest.raises(ValidationError):
        Assignment(provider="openai", model_id="x" * 5)
    with pytest.raises(ValidationError):
        Assignment(provider="ollama", model_id="bad model id")


# ---------------------------------------------------------------- key storage
def test_keys_are_stored_on_the_backend_only_and_never_returned(ctl, tmp_path):
    c, keys = app_for(ctl, tmp_path, [])
    pid = make_project(c, plan=PAID_PLAN)
    assert c.put("/v1/providers/anthropic/key", json={"key": KEY}, headers=auth(TOK_B)).status_code == 403  # not an admin
    assert c.put("/v1/providers/anthropic/key", json={"key": "short"}, headers=auth()).status_code == 422
    assert c.put("/v1/providers/ollama/key", json={"key": KEY}, headers=auth()).status_code == 400  # local needs no key
    assert c.put("/v1/providers/anthropic/key", json={"key": KEY}, headers=auth()).status_code == 204
    assert keys.get("anthropic") == KEY and keys.source("anthropic") == "stored"
    seen = [c.get("/v1/providers", headers=auth()), c.get(f"/v1/projects/{pid}/routing", headers=auth())]
    for r in seen:
        assert r.status_code == 200 and KEY not in r.text and "sk-" not in r.text
    prov = {p["name"]: p for p in seen[0].json()["providers"]}
    assert prov["anthropic"] == {"name": "anthropic", "kind": "paid", "configured": True, "key_source": "stored"} and prov["ollama"]["configured"]
    assert seen[0].json()["can_manage_keys"] is True and c.get("/v1/providers", headers=auth(TOK_B)).json()["can_manage_keys"] is False
    assert c.delete("/v1/providers/anthropic/key", headers=auth()).status_code == 204 and not keys.has("anthropic")
    assert c.delete("/v1/providers/anthropic/key", headers=auth()).status_code == 404
    assert "sk-test" not in (tmp_path / "keys.json").read_text(encoding="utf-8")  # removed from disk too


def test_a_key_is_never_in_the_database_or_a_validation_error(ctl, tmp_path, dsn):
    c, keys = app_for(ctl, tmp_path, [])
    r = c.put("/v1/providers/anthropic/key", json={"key": KEY + " has spaces"}, headers=auth())
    assert r.status_code == 400 and KEY not in r.text
    r = c.put("/v1/providers/anthropic/key", json={"key": 123}, headers=auth())
    assert r.status_code == 422 and KEY not in r.text
    c.put("/v1/providers/anthropic/key", json={"key": KEY}, headers=auth())
    dump = json.dumps(q(dsn, "SELECT * FROM approval_events", ()) or [], default=str) + json.dumps(q(dsn, "SELECT * FROM api_idempotency", ()) or [], default=str)
    assert KEY not in dump
    if os.name != "nt":
        assert (tmp_path / "keys.json").stat().st_mode & 0o077 == 0


# ---------------------------------------------------------------- approval is explicit and tied to the plan and budget
def test_paid_routing_needs_explicit_confirmation_of_paid_use_and_the_exact_budget(ctl, tmp_path):
    c, _ = app_for(ctl, tmp_path, [])
    pid = make_project(c, plan=PAID_PLAN)
    approve(c, pid)
    st = c.get(f"/v1/projects/{pid}/routing", headers=auth()).json()
    assert st["is_default"] and st["effective"] == "local" and st["active"] is None and st["plan_budget_microusd"] == 1_000_000
    v = propose(c, pid, HYBRID)
    assert c.get(f"/v1/projects/{pid}/routing", headers=auth()).json()["is_default"]  # a proposal changes nothing
    assert decide(c, pid, v).status_code == 409  # no confirm_paid
    assert decide(c, pid, v, confirm_paid=True).status_code == 409  # no budget confirmation
    assert decide(c, pid, v, confirm_paid=True, confirm_budget_microusd=999).status_code == 409  # wrong figure
    assert decide(c, pid, v, confirm_paid=True, confirm_budget_microusd=1_000_000).status_code == 200
    st = c.get(f"/v1/projects/{pid}/routing", headers=auth()).json()
    assert st["effective"] == "hybrid" and not st["is_default"] and st["approval_current"] is True
    assert st["active"]["approved_budget_microusd"] == 1_000_000 and st["active"]["decided_by"] == "alice"
    assert decide(c, pid, v, confirm_paid=True, confirm_budget_microusd=1_000_000).status_code == 409  # already decided
    assert c.get(f"/v1/projects/{pid}/routing", headers=auth(TOK_B)).status_code == 404  # owner only


def test_paid_routing_is_refused_under_a_zero_budget_or_a_budget_too_small_for_one_call(ctl, tmp_path):
    c, _ = app_for(ctl, tmp_path, [])
    free = make_project(c)  # budget 0
    approve(c, free)
    v = propose(c, free, CLOUD)
    assert decide(c, free, v, confirm_paid=True, confirm_budget_microusd=0).status_code == 409
    tiny = make_project(c, plan=PAID_PLAN | {"budget_microusd": 1000})
    approve(c, tiny)
    v = propose(c, tiny, CLOUD)
    assert decide(c, tiny, v, confirm_paid=True, confirm_budget_microusd=1000).status_code == 409  # cannot cover one call's reservation
    assert decide(c, free, propose(c, free, {"mode": "local", "assignments": {a: A() for a in ("analysis", "verification", "synthesis")}})).status_code == 200  # local needs none


def test_changing_the_plan_budget_invalidates_a_paid_approval(ctl, tmp_path):
    built = []
    c, keys = app_for(ctl, tmp_path, built)
    keys.put("anthropic", KEY)
    pid = make_project(c, plan=PAID_PLAN)
    approve(c, pid)
    assert decide(c, pid, propose(c, pid, HYBRID), confirm_paid=True, confirm_budget_microusd=1_000_000).status_code == 200
    r = c.post(f"/v1/projects/{pid}/plan-versions", json=PAID_PLAN | {"budget_microusd": 2_000_000}, headers=auth(key="plan-bigger-0001"))
    assert r.status_code == 201
    assert c.post(f"/v1/projects/{pid}/plan-versions/2/decision", json={"approve": True}, headers=auth(key="plan-bigger-0002")).status_code == 200
    st = c.get(f"/v1/projects/{pid}/routing", headers=auth()).json()
    assert st["approval_current"] is False
    r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-stale-0001"))
    assert r.status_code == 409 and r.json() == {"error": "routing_not_approved"} and built == []  # nothing was built, nothing was called
    assert c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"] == []


# ---------------------------------------------------------------- a run: per-agent models, accounting, budget, no fallback
def test_a_missing_key_refuses_the_run_and_never_falls_back_to_a_local_model(ctl, tmp_path):
    built = []
    c, keys = app_for(ctl, tmp_path, built)
    pid = make_project(c, plan=PAID_PLAN)
    approve(c, pid)
    assert decide(c, pid, propose(c, pid, HYBRID), confirm_paid=True, confirm_budget_microusd=1_000_000).status_code == 200
    r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-nokey-0001"))
    assert r.status_code == 409 and r.json() == {"error": "provider_key_missing"}
    assert built == [] and c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"] == []


def test_a_hybrid_run_uses_each_agents_model_and_accounts_tokens_and_cost_per_model(ctl, tmp_path, dsn):
    built = []
    c, keys = app_for(ctl, tmp_path, built)
    keys.put("anthropic", KEY)
    pid = make_project(c, plan=PAID_PLAN)
    approve(c, pid)
    assert decide(c, pid, propose(c, pid, HYBRID), confirm_paid=True, confirm_budget_microusd=1_000_000).status_code == 200
    assert c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-hybrid-0001")).status_code == 202
    assert c.app.state.executor.wait_idle(120)
    models = built[0]
    assert models["analysis"].calls["analyze"] > 0 and models["verification"].calls["verify"] > 0 and models["synthesis"].calls["synthesize"] == 1
    assert models["analysis"].calls["verify"] == 0 and models["verification"].calls["analyze"] == 0  # each model served only its own agent
    rows = {r["agent_id"]: r for r in q(dsn, "SELECT t.agent_id, u.model_id, sum(u.actual_microusd) AS cost, sum(u.input_tokens) AS tin, max(u.reservation_microusd) AS res "
                                             "FROM usage_events u JOIN tasks t ON t.task_id = u.task_id WHERE u.project_id = %s GROUP BY t.agent_id, u.model_id", (pid,))}
    assert rows["analysis"]["model_id"] == "local-a" and rows["analysis"]["cost"] == 0 and rows["analysis"]["res"] == 0
    assert rows["verification"]["model_id"] == "local-v" and rows["verification"]["cost"] == 0
    assert rows["synthesis"]["model_id"] == "paid-model-1" and rows["synthesis"]["cost"] == 4000 and rows["synthesis"]["res"] == PAID_CALL and rows["synthesis"]["tin"] > 0
    b = q(dsn, "SELECT ceiling_microusd, confirmed_spend_microusd, reserved_microusd FROM budget_accounts WHERE project_id = %s", (pid,))[0]
    assert b["ceiling_microusd"] == 1_000_000 and b["confirmed_spend_microusd"] == 4000 and b["reserved_microusd"] == 0  # reservation released, real cost booked
    assert KEY not in json.dumps(q(dsn, "SELECT * FROM usage_events WHERE project_id = %s", (pid,)), default=str)


def test_a_failing_paid_provider_never_triggers_a_fallback(ctl):
    cfg = RoutingConfig(**HYBRID)
    pipe, models = routed_pipeline(ctl, cfg, paid_fail={"synthesize": 99})  # the paid provider keeps timing out
    local_synth = Tagged("local-synth-fallback")  # a tempting free model that must never be used
    pipe.models["extra"] = local_synth
    pid = ctl.create_project(Principal("alice"), "T", __import__("backend.researchmind.contracts", fromlist=["Plan"]).Plan(**PAID_PLAN))
    ctl.approve_plan(Principal("alice"), pid, 1, approve=True)
    pipe.run_cycle(Principal("alice"), pid, "run-fallback-0001", worker_id="t")
    assert models["synthesis"].calls["synthesize"] >= 1  # it was tried (and retried) on the SAME provider
    assert models["analysis"].calls["synthesize"] == 0 and models["verification"].calls["synthesize"] == 0 and local_synth.calls["synthesize"] == 0
    assert ctl.latest_report(Principal("alice"), pid) is None  # no report: nothing silently produced it another way


def test_cache_keys_are_per_agent_and_model_and_the_budget_blocks_overspend(ctl):
    cfg = RoutingConfig(**HYBRID)
    p1, _ = routed_pipeline(ctl, cfg)
    p2, _ = routed_pipeline(ctl, RoutingConfig(mode="hybrid", assignments=HYBRID["assignments"] | {"analysis": A(model_id="local-other")}))
    args = ("analyze", Agent.ANALYSIS, "h" * 64, None)
    assert p1._key_for(*args) != p2._key_for(*args)  # another model never reuses this one's cached answer
    sargs = ("synthesize", Agent.SYNTHESIS, "h" * 64, None)
    assert p1._key_for(*sargs) == p2._key_for(*sargs)  # an unchanged agent keeps its cache
    assert (p1.est["analysis"], p1.est["verification"], p1.est["synthesis"]) == (0, 0, PAID_CALL)
    with pytest.raises(RoutingRefused):
        assert_routed_plan(__import__("backend.researchmind.contracts", fromlist=["Plan"]).Plan(**PAID_PLAN | {"budget_microusd": PAID_CALL - 1}), cfg)
    with pytest.raises(RoutingRefused):
        assert_routed_plan(__import__("backend.researchmind.contracts", fromlist=["Plan"]).Plan(**PAID_PLAN | {"max_concurrency": 2}), cfg)


# ---------------------------------------------------------------- the real wiring, with fake transports
class FakeOllama:
    def __init__(self):
        self.checked = []

    def ensure_installed(self, model):
        self.checked.append(model)

    def complete(self, **kw):
        raise AssertionError("no model call in a wiring test")


def test_build_routed_pipeline_wires_each_agent_to_its_provider_and_refuses_without_a_key(ctl, tmp_path):
    cfg = RoutingConfig(**HYBRID)
    ollama, made = FakeOllama(), []
    with pytest.raises(ProviderKeyMissing):
        build_routed_pipeline(ctl, cfg, store(tmp_path), env={}, ollama=ollama, source=FixtureSource(), paid_transport=lambda p, k: made.append((p, k)))
    assert ollama.checked == [] and made == []  # refused before anything was contacted
    keys = store(tmp_path)
    keys.put("anthropic", KEY)
    pipe = build_routed_pipeline(ctl, cfg, keys, env={}, ollama=ollama, source=FixtureSource(), paid_transport=lambda p, k: made.append((p, k)) or object())
    assert made == [("anthropic", KEY)] and sorted(ollama.checked) == ["local-a", "local-v"]
    assert all(isinstance(m, LLMProvider) for m in pipe.models.values())
    assert [pipe.models[a].model_id for a in ("analysis", "verification", "synthesis")] == ["local-a", "local-v", "paid-model-1"]
    assert {a: pipe.est[a] for a in ("analysis", "verification", "synthesis")} == {"analysis": 0, "verification": 0, "synthesis": PAID_CALL} and pipe.eval_mode == "live"
    assert KEY not in repr(pipe.models) and KEY not in repr(vars(pipe).get("est"))
    assert keys.source("anthropic") == "stored"


def test_keys_from_the_environment_work_and_are_reported_as_such(tmp_path):
    k = SecretStore(tmp_path / "none.json", env={"RM_KEY_ANTHROPIC": KEY})
    assert k.has("anthropic") and k.source("anthropic") == "environment" and k.get("anthropic") == KEY
    assert not SecretStore(tmp_path / "none.json", env={}).has("anthropic")


def test_the_key_file_is_owner_only_on_this_platform(tmp_path):
    k = SecretStore(tmp_path / "vault" / "keys.json", env={})
    k.put("anthropic", KEY)
    assert k.permissions_ok(), "only the current user may open the key file (Windows ACL: a single entry; POSIX: mode 0600)"
    k.put("anthropic", KEY + "2")  # a replacement keeps it that way
    assert k.permissions_ok() and k.get("anthropic") == KEY + "2"


def test_the_dashboard_origin_may_preflight_key_and_routing_writes(ctl, tmp_path):
    from backend.researchmind.security import ApiConfig
    app = create_app(ctl, token_hashes=HASHES, secrets=store(tmp_path), config=ApiConfig(cors_origins=("http://localhost:5173",)))
    c = client(app)
    for method, path in (("PUT", "/v1/providers/anthropic/key"), ("DELETE", "/v1/providers/anthropic/key"), ("POST", f"/v1/projects/{uuid.uuid4()}/routing")):
        r = c.options(path, headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": method, "Access-Control-Request-Headers": "authorization,content-type,idempotency-key"})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "http://localhost:5173", (method, r.status_code)
    r = c.options("/v1/providers/anthropic/key", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"})
    assert "access-control-allow-origin" not in r.headers
