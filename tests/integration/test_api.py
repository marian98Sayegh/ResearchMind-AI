"""Stage 9: the local HTTP API. Real controller + real (test) database; the research pipeline is the offline fixture one re-labelled as a free source,
so there is no network, no model server and no cost. Tokens and the database password must never appear in a response or a log line."""
import json
import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource
from backend.researchmind.api import DISCLOSURES, Busy, RunExecutor, create_app, is_loopback, parse_token_hashes, token_hash
from backend.researchmind.controller import Controller, Principal
from backend.researchmind.errors import IdempotencyConflict
from backend.researchmind.pipeline import Pipeline
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db
TOK_A, TOK_B = "tok-alice-" + "a" * 30, "tok-bob-" + "b" * 30
HASHES = {token_hash(TOK_A): "alice", token_hash(TOK_B): "bob"}
PLAN = dict(question="Q", scope="S", approved_sources=["openalex"], allow_preprints=True, target_papers=10, daily_cap=5, max_search_attempts=3,
            max_debate_rounds=2, budget_microusd=0, timezone="Asia/Jerusalem", report_language="en", stopping_criteria=["C"])


def client(app, **kw):
    """Requests carry a loopback Host header, like a real local caller (the API refuses unknown hosts)."""
    return TestClient(app, base_url="http://127.0.0.1:8765", **kw)


def fixture_pipeline(ctl):
    return Pipeline(ctl, FixtureSource(as_source="openalex"), FixtureModel(price_microusd=0), estimates={"analysis": 0, "verification": 0, "synthesis": 0})


@pytest.fixture
def api(ctl):
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: fixture_pipeline(ctl))
    return client(app), app


def auth(tok=TOK_A, key=None):
    h = {"Authorization": f"Bearer {tok}"}
    return h | ({"Idempotency-Key": key} if key else {})


def make_project(c, key=None, tok=TOK_A, plan=PLAN):
    key = key or "create-" + uuid.uuid4().hex
    r = c.post("/v1/projects", json={"title": "T", "plan": plan}, headers=auth(tok, key))
    assert r.status_code == 201, r.text
    return r.json()["project_id"]


def approve(c, pid, tok=TOK_A, key=None):
    key = key or "approve-" + pid
    r = c.post(f"/v1/projects/{pid}/plan-versions/1/decision", json={"approve": True}, headers=auth(tok, key))
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- authentication
def test_requests_without_valid_credentials_are_refused(api):
    c, _ = api
    pid = make_project(c)
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": f"Basic {TOK_A}"}, {"Authorization": "Bearer "}):
        assert c.get(f"/v1/projects/{pid}", headers=headers).status_code == 401
    assert c.get("/healthz").status_code == 200 and c.get("/healthz").json() == {"ok": True}  # liveness only, no data


def test_only_token_hashes_are_configured_and_an_api_without_tokens_refuses_to_start(ctl):
    assert parse_token_hashes(f"alice:{token_hash(TOK_A)}") == {token_hash(TOK_A): "alice"}
    for bad in ("alice:plaintexttoken", "alice", ":" + "a" * 64):
        with pytest.raises(ValueError):
            parse_token_hashes(bad)
    with pytest.raises(RuntimeError):
        create_app(ctl, token_hashes={}, scheduler_tokens={})


def test_the_api_exposes_no_schema_or_docs_surface(api):
    c, _ = api
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404


# ---------------------------------------------------------------- authorization
def test_a_project_is_invisible_to_everyone_but_its_owner(api):
    c, _ = api
    pid = make_project(c)
    ghost = "00000000-0000-4000-8000-000000000000"
    for method, path, kw in (("get", f"/v1/projects/{pid}", {}), ("get", f"/v1/projects/{pid}/metrics", {}), ("get", f"/v1/projects/{pid}/reports/latest", {}),
                             ("get", f"/v1/projects/{pid}/runs/{ghost}", {}), ("post", f"/v1/projects/{pid}/runs", {}),
                             ("post", f"/v1/projects/{pid}/plan-versions", {"json": PLAN}),
                             ("post", f"/v1/projects/{pid}/plan-versions/1/decision", {"json": {"approve": True}})):
        other = getattr(c, method)(path, headers=auth(TOK_B, "other-key-0001"), **kw)
        missing = getattr(c, method)(path.replace(pid, ghost), headers=auth(TOK_A, "other-key-0002"), **kw)
        assert (other.status_code, other.json()) == (404, {"error": "not_found"}) == (missing.status_code, missing.json()), path
    assert c.get(f"/v1/projects/{pid}", headers=auth(TOK_A)).status_code == 200


# ---------------------------------------------------------------- idempotency and validation
def test_creating_a_project_is_idempotent_and_a_reused_key_with_a_different_body_is_refused(api, dsn):
    c, _ = api
    a = make_project(c, key="same-key-00001")
    assert make_project(c, key="same-key-00001") == a
    assert q(dsn, "SELECT count(*) AS n FROM api_idempotency WHERE user_id = 'alice' AND idem_key = 'same-key-00001'")[0]["n"] == 1
    assert q(dsn, "SELECT count(*) AS n FROM projects WHERE project_id = %s", (a,))[0]["n"] == 1
    r = c.post("/v1/projects", json={"title": "OTHER", "plan": PLAN}, headers=auth(TOK_A, "same-key-00001"))
    assert (r.status_code, r.json()["error"]) == (409, "idempotency_key_reused_with_different_request")
    assert make_project(c, key="same-key-00001", tok=TOK_B) != a  # keys are scoped per user


def test_concurrent_duplicate_requests_create_exactly_one_project(ctl, dsn):
    from backend.researchmind.contracts import Plan
    who, plan = Principal("carol"), Plan(**PLAN)
    with ThreadPoolExecutor(6) as ex:
        ids = list(ex.map(lambda _: ctl.create_project(who, "T", plan, idem=("race-key-000001", "a" * 64)), range(6)))
    assert len(set(ids)) == 1 and q(dsn, "SELECT count(*) AS n FROM projects WHERE owner_id = 'carol'")[0]["n"] == 1
    with pytest.raises(IdempotencyConflict):
        ctl.create_project(who, "T", plan, idem=("race-key-000001", "b" * 64))


def test_mutations_need_an_idempotency_key_and_only_local_free_plans_are_accepted(api):
    c, _ = api
    assert c.post("/v1/projects", json={"title": "T", "plan": PLAN}, headers=auth()).status_code == 400
    assert c.post("/v1/projects", json={"title": "T", "plan": PLAN}, headers=auth(key="short")).status_code == 400
    paid = c.post("/v1/projects", json={"title": "T", "plan": PLAN | {"budget_microusd": 5_000_000}}, headers=auth(key="paid-key-0001"))
    other_source = c.post("/v1/projects", json={"title": "T", "plan": PLAN | {"approved_sources": ["pubmed"]}}, headers=auth(key="src-key-00001"))
    assert paid.status_code == 201 and other_source.status_code == 400  # a budget is only a proposal; paid runs also need approved routing (Stage 14)


def test_validation_errors_never_echo_the_input(api):
    c, _ = api
    r = c.post("/v1/projects", json={"title": "", "plan": {"question": "SECRET-INPUT-VALUE"}}, headers=auth(key="bad-body-0001"))
    assert r.status_code == 422 and "SECRET-INPUT-VALUE" not in r.text
    assert c.post("/v1/projects", content=b"x" * 70_000, headers=auth(key="big-body-0001") | {"Content-Type": "application/json"}).status_code == 413


# ---------------------------------------------------------------- plan approval and runs
def test_a_run_needs_an_approved_plan_and_approval_is_idempotent(api):
    c, _ = api
    pid = make_project(c)
    assert c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-" + pid)).status_code == 409   # not approved yet
    approve(c, pid)
    approve(c, pid)  # same key: replayed, not an error
    assert c.get(f"/v1/projects/{pid}", headers=auth()).json()["status"] == "ACTIVE"


def test_a_run_executes_asynchronously_and_its_results_are_reachable(api):
    c, app = api
    pid = make_project(c)
    approve(c, pid)
    r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-" + pid))
    assert r.status_code == 202 and r.json()["status"] == "started"
    run_id = r.json()["run_id"]
    assert app.state.executor.wait_idle(120)
    st = c.get(f"/v1/projects/{pid}/runs/{run_id}", headers=auth()).json()
    assert st["status"] in ("committed", "partial") and sum(st["tasks"].values()) > 0
    rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).json()
    assert rep["statements"] and rep["markdown"] and rep["disclosures"] == list(DISCLOSURES) and rep["stale"] is False
    m = c.get(f"/v1/projects/{pid}/metrics", headers=auth()).json()
    assert m["usage"]["actual_microusd"] == 0 and m["runs"] and m["disclosures"] == list(DISCLOSURES) and "relations" in m
    again = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-" + pid))   # retry of the same request
    assert (again.status_code, again.json()["run_id"], again.json()["status"]) == (200, run_id, "duplicate_completed")
    assert q(dsn_of(app), "SELECT count(*) AS n FROM runs WHERE project_id = %s", (pid,))[0]["n"] == 1


def dsn_of(app):
    return app.state.dsn


class Blocking:
    """A pipeline stub that holds its run until released: proves the request returns before the work finishes."""
    def __init__(self, ctl):
        self.ctl, self.release, self.started = ctl, threading.Event(), threading.Event()

    def execute(self, who, project_id, start):
        self.started.set()
        self.release.wait(30)
        self.ctl.commit_run(start.handle, "committed", {}, {"stage": "research"})


def test_the_worker_pool_is_bounded_and_a_busy_pool_never_leaves_a_leased_run(ctl, dsn):
    stub = Blocking(ctl)
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: stub, executor=RunExecutor(ctl, max_workers=1, max_waiting=0))
    c = client(app)
    p1, p2 = make_project(c, key="proj-key-00001"), make_project(c, key="proj-key-00002")
    approve(c, p1, key="appr-key-00001"), approve(c, p2, key="appr-key-00002")
    first = c.post(f"/v1/projects/{p1}/runs", headers=auth(key="run-" + p1))
    assert first.status_code == 202 and stub.started.wait(10)
    assert c.get(f"/v1/projects/{p1}/runs/{first.json()['run_id']}", headers=auth()).json()["status"] == "running"   # answered while still running
    busy = c.post(f"/v1/projects/{p2}/runs", headers=auth(key="run-key-000002"))
    assert (busy.status_code, busy.json()) == (429, {"error": "worker_pool_busy"})
    assert q(dsn, "SELECT count(*) AS n FROM runs WHERE project_id = %s", (p2,))[0]["n"] == 0   # nothing was started for the rejected request
    same_project = c.post(f"/v1/projects/{p1}/runs", headers=auth(key="run-" + p1))
    assert same_project.status_code == 429   # capacity is checked before anything is started
    stub.release.set()
    assert app.state.executor.wait_idle(30)


def test_a_crashing_run_is_marked_failed_and_leaks_nothing(ctl, dsn, caplog):
    class Boom:
        def execute(self, *a):
            raise RuntimeError("connection string host=127.0.0.1 password=not-a-real-password-sentinel")
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: Boom())
    c = client(app)
    pid = make_project(c)
    approve(c, pid)
    with caplog.at_level(logging.DEBUG):
        r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-" + pid))
        assert app.state.executor.wait_idle(30)
    assert r.status_code == 202
    assert c.get(f"/v1/projects/{pid}/runs/{r.json()['run_id']}", headers=auth()).json()["status"] == "failed"
    assert "not-a-real-password-sentinel" not in caplog.text and "RuntimeError" in caplog.text


# ---------------------------------------------------------------- credentials stay out of responses and logs
def test_neither_tokens_nor_connection_secrets_reach_responses_or_logs(ctl, caplog):
    def broken():
        raise RuntimeError("cannot reach host=127.0.0.1 password=not-a-real-password-sentinel")
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=broken)
    c = client(app, raise_server_exceptions=False)
    pid = make_project(c)
    approve(c, pid)
    with caplog.at_level(logging.DEBUG):
        r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="run-" + pid))
        c.get(f"/v1/projects/{pid}", headers={"Authorization": "Bearer wrong-token-value"})
    assert (r.status_code, r.json()) == (503, {"error": "local_model_unavailable"})
    blob = caplog.text + r.text
    assert TOK_A not in blob and "wrong-token-value" not in blob and "not-a-real-password-sentinel" not in blob and "Authorization" not in blob
    assert "POST /v1/projects/" in caplog.text  # method and path are logged, nothing else


def test_unhandled_errors_return_a_generic_body(ctl, monkeypatch):
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None)
    c = client(app, raise_server_exceptions=False)
    pid = make_project(c)
    monkeypatch.setattr(ctl, "operational_metrics", lambda *a: (_ for _ in ()).throw(ValueError("password=not-a-real-password-sentinel")))
    r = c.get(f"/v1/projects/{pid}/metrics", headers=auth())
    assert (r.status_code, r.json()) == (500, {"error": "internal_error"})


def test_local_binding_is_the_default_and_only_loopback_is_local():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("localhost")
    assert not is_loopback("0.0.0.0") and not is_loopback("192.168.1.20")
    script = open(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "serve_api.py"), encoding="utf-8").read()
    assert 'default="127.0.0.1"' in script and "--allow-nonlocal" in script


# ---------------------------------------------------------------- honesty about results
def test_replication_is_never_labelled_as_proven(ctl, monkeypatch):
    app = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None)
    c = client(app)
    pid = make_project(c)
    real = ctl.operational_metrics

    def with_relations(*a):
        m = real(*a)
        m["relations"]["current_by_type"] = {"INDEPENDENT_REPLICATION": 1, "PARAPHRASE": 2, "DIRECT_CONTRADICTION": 1, "AMBIGUOUS": 3}
        return m
    monkeypatch.setattr(ctl, "operational_metrics", with_relations)
    m = c.get(f"/v1/projects/{pid}/metrics", headers=auth()).json()
    assert m["relations"]["current_by_type"] == {"possible_independent_replication": 1, "similar_wording": 2, "candidate_contradiction": 1, "ambiguous": 3}
    assert "independent_replication" not in m["relations"]["current_by_type"]   # the bare, proven-sounding name never appears
    text = " ".join(m["disclosures"]).lower()
    assert "not independent replication" in text and "has not been independently confirmed" in text
    assert "full-text analysis is deferred" in text and "uncalibrated" in text and "statistical acceptance" in text
