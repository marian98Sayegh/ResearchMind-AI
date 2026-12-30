"""Stage 15: scheduled daily research via n8n. MOCKS ONLY: a small n8n simulator executes the generated workflow JSON against the in-process API (Host
header host.docker.internal, as a container would send), models are offline fixtures. No Docker call, no network, no Ollama, no paid API, no real run."""
import json
import re
import uuid
from datetime import date
import pytest
from backend.researchmind.api import create_app, parse_scheduler_tokens, token_hash
from backend.researchmind.controller import Principal
from backend.researchmind.routing import SecretStore
from backend.researchmind.security import ApiConfig
from scripts.build_n8n_workflow import CREDENTIAL, DEFAULT_BASE, build
from .test_api import HASHES, PLAN, TOK_A, approve, auth, client, make_project
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)
from .test_stage13_fixes import pipe as fixture_pipe
from .test_stage14_routing import CLOUD, HYBRID, KEY, PAID_PLAN, decide, propose

pytestmark = pytest.mark.db
SCHED = "sched-token-" + "s" * 30
HOSTS = ApiConfig(allowed_hosts=("127.0.0.1", "localhost", "host.docker.internal"))


def app_for(ctl, pid=None, tmp_path=None, scheduler=True, factory_calls=None, **kw):
    sched = {token_hash(SCHED): ("alice", None, str(pid))} if scheduler and pid else {}

    def factory():
        if factory_calls is not None:
            factory_calls.append(1)
        return fixture_pipe(ctl)[0]
    return create_app(ctl, token_hashes=HASHES, pipeline_factory=factory, scheduler_tokens=sched, config=HOSTS,
                      secrets=SecretStore((tmp_path or __import__("pathlib").Path(".")) / "k.json", env={}), **kw)


def docker_client(app):
    from fastapi.testclient import TestClient
    return TestClient(app, base_url="http://host.docker.internal:8765")  # what the n8n container sends: Host: host.docker.internal:8765


def sauth(tok=SCHED):
    return {"Authorization": f"Bearer {tok}"}


def mkproject(ctl, **plan):
    c = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens={}))
    pid = make_project(c, plan={**PLAN, "timezone": "UTC", "stopping_criteria": ["x"], **plan})
    approve(c, pid)
    return pid


# ---------------------------------------------------------------- an n8n simulator: runs the workflow JSON, nothing else
def simulate(wf: dict, c, credentials: dict) -> dict:
    """Execute the workflow's nodes from the schedule trigger exactly as wired, sending the HTTP nodes to the API client."""
    by = {n["name"]: n for n in wf["nodes"]}
    out, trail = {}, []
    node = next(n["name"] for n in wf["nodes"] if n["type"] == "n8n-nodes-base.scheduleTrigger")
    while node:
        n = by[node]
        trail.append(node)
        t = n["type"]
        if t.endswith("httpRequest"):
            cred = credentials.get(n["credentials"]["httpHeaderAuth"]["name"])
            url = n["parameters"]["url"].lstrip("=")
            url = re.sub(r"\{\{ \$\('Start run'\)\.item\.json\.body\.run_id \}\}", lambda _: out["Start run"]["body"]["run_id"], url)
            assert "{{" not in url, url
            path = url.replace(DEFAULT_BASE, "")
            r = c.request(n["parameters"]["method"], path, headers={"Authorization": cred} if cred else {})
            out[node] = {"statusCode": r.status_code, "body": r.json() if r.content else {}}
        elif t.endswith(".if"):
            prev = out[trail[-2]]
            assert n["parameters"]["conditions"]["conditions"][0]["leftValue"] == "={{ $json.statusCode === 200 && $json.body.eligible === true }}"
            ok = prev["statusCode"] == 200 and prev["body"].get("eligible") is True
            out[node] = prev
            node = _next(wf, node, 0 if ok else 1)
            continue
        elif t.endswith(".set"):
            prev = out[trail[-2]]
            body = prev["body"]
            out[node] = {"skipped": True, "reason_code": body.get("reason_code") or "eligibility_unavailable", "reason": body.get("reason") or f"HTTP {prev['statusCode']}"}
        node = _next(wf, node, 0)
    return {"trail": trail, "out": out}


def _next(wf, node, branch):
    outs = wf["connections"].get(node, {}).get("main", [])
    return outs[branch][0]["node"] if branch < len(outs) and outs[branch] else None


# ---------------------------------------------------------------- authentication: project-scoped, narrow, owner-bound
def test_scheduler_token_parsing_and_collisions():
    pid = str(uuid.uuid4())
    h = "a" * 64
    assert parse_scheduler_tokens(f"alice:{h}:{pid}:2027-01-31") == {h: ("alice", date(2027, 1, 31), pid)}
    for bad in (f"alice:{h}", f"alice:short:{pid}", f"alice:{h}:not-a-uuid", f"alice:{h}:{pid}:31-01-2027"):
        with pytest.raises(ValueError):
            parse_scheduler_tokens(bad)
    with pytest.raises(RuntimeError):
        create_app(None, token_hashes={h: "bob"}, scheduler_tokens={h: ("alice", None, pid)})  # type: ignore[arg-type]


def test_a_scheduler_token_can_only_schedule_its_own_project(ctl, tmp_path):
    pid, other = mkproject(ctl), mkproject(ctl)
    c = docker_client(app_for(ctl, pid, tmp_path))
    assert c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).status_code == 200
    assert c.get(f"/v1/projects/{pid}/runs", headers=sauth()).status_code == 200
    for method, path in (("GET", f"/v1/projects/{pid}"), ("GET", f"/v1/projects/{pid}/reports/latest"), ("GET", f"/v1/projects/{pid}/routing"),
                         ("POST", f"/v1/projects/{pid}/plan-versions/1/decision"), ("POST", f"/v1/projects/{pid}/routing"), ("GET", "/v1/projects"),
                         ("GET", "/v1/providers"), ("PUT", "/v1/providers/anthropic/key"), ("GET", f"/v1/projects/{other}/eligibility"),
                         ("POST", f"/v1/projects/{other}/runs"), ("GET", f"/v1/projects/{pid}/metrics")):
        r = c.request(method, path, headers=sauth() | {"Idempotency-Key": "x-key-00000001"}, json={"approve": True})
        assert r.status_code == 403 and r.json() == {"error": "forbidden_scope"}, (method, path, r.status_code)
    assert c.get(f"/v1/projects/{pid}/eligibility", headers=auth(TOK_A)).status_code == 200  # the owner's own token is unchanged


def test_the_docker_host_name_is_allowed_only_when_configured(ctl):
    pid = mkproject(ctl)
    sched = {token_hash(SCHED): ("alice", None, pid)}
    plain = create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens=sched)  # default config: loopback names only
    assert docker_client(plain).get("/healthz").status_code == 400
    ok = docker_client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens=sched, config=HOSTS))
    assert ok.get("/healthz").status_code == 200 and ok.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).status_code == 200
    from fastapi.testclient import TestClient
    assert TestClient(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens=sched, config=HOSTS),
                      base_url="http://evil.example:8765").get("/healthz").status_code == 400  # a rebinding host is still refused


# ---------------------------------------------------------------- eligibility
def test_eligibility_reflects_plan_stopping_daily_cap_and_budget(ctl, tmp_path):
    c0 = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens={}))
    unapproved = make_project(c0)  # created but never approved
    c = docker_client(app_for(ctl, unapproved, tmp_path))
    e = c.get(f"/v1/projects/{unapproved}/eligibility", headers=sauth()).json()
    assert e["eligible"] is False and e["reason_code"] == "not_active" and e["schedule_key"] is None
    pid = mkproject(ctl, target_papers=3, daily_cap=2)
    c = docker_client(app_for(ctl, pid, tmp_path))
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is True and e["local_default"] is True and e["would_resume"] is False
    assert e["schedule_key"].startswith(f"sched-{pid}-") and {x["name"] for x in e["checks"]} >= {"approved_active_plan", "no_overlapping_run", "stopping_and_daily_cap", "budget", "routing"}
    assert next(x for x in e["checks"] if x["name"] == "budget")["detail"] == "budget $0: local inference only"
    fixture_pipe(ctl)[0].run_cycle(Principal("alice"), uuid.UUID(pid), "manual-run-0001", worker_id="t")  # a normal run uses today's cap
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is False and e["reason_code"] == "daily_cap" and "daily cap reached" in e["reason"]
    done = mkproject(ctl, target_papers=1, daily_cap=5)
    fixture_pipe(ctl)[0].run_cycle(Principal("alice"), uuid.UUID(done), "manual-run-0002", worker_id="t")
    c = docker_client(app_for(ctl, done, tmp_path))
    e = c.get(f"/v1/projects/{done}/eligibility", headers=sauth()).json()
    assert e["eligible"] is False and e["reason_code"] == "stopping_criteria_met"
    assert c.post(f"/v1/projects/{done}/runs", headers=sauth()).json() == {"error": "not_eligible", "reason_code": "stopping_criteria_met"}
    assert len(q(ctl.dsn, "SELECT 1 FROM runs WHERE project_id = %s", (done,))) == 1  # nothing new was started


def test_a_budgeted_plan_is_ineligible_until_its_paid_routing_is_current_and_keyed(ctl, tmp_path):
    keys = SecretStore(tmp_path / "k.json", env={})
    c0 = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens={}, secrets=keys))
    pid = make_project(c0, plan=PAID_PLAN)
    approve(c0, pid)
    c = docker_client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, scheduler_tokens={token_hash(SCHED): ("alice", None, pid)}, config=HOSTS, secrets=keys))
    assert c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()["eligible"] is True  # budget but default local routing: still $0 inference
    v = propose(c0, pid, HYBRID)
    assert c0.post(f"/v1/projects/{pid}/routing/{v}/decision", json={"approve": True, "confirm_paid": True, "confirm_budget_microusd": 1_000_000},
                   headers=auth(key="decide-" + uuid.uuid4().hex)).status_code == 200
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is False and e["reason_code"] == "provider_key_missing" and e["local_default"] is False
    keys.put("anthropic", KEY)
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is True and next(x for x in e["checks"] if x["name"] == "budget")["ok"]


# ---------------------------------------------------------------- starting: no duplicates, no overlap, resume
def test_a_scheduled_start_runs_once_per_day_with_the_schedule_trigger_and_never_overlaps(ctl, dsn, tmp_path):
    pid = mkproject(ctl, target_papers=3, daily_cap=5)
    calls = []
    app = app_for(ctl, pid, tmp_path, factory_calls=calls)
    c = docker_client(app)
    r = c.post(f"/v1/projects/{pid}/runs", headers=sauth() | {"Idempotency-Key": "ignored-client-key-1"})
    assert r.status_code == 202, r.text
    assert app.state.executor.wait_idle(120)
    rows = q(dsn, "SELECT idem_key, trigger_kind, status FROM runs WHERE project_id = %s", (pid,))
    assert len(rows) == 1 and rows[0]["trigger_kind"] == "schedule" and rows[0]["idem_key"].startswith(f"sched-{pid}-")  # the server's key, not the client's
    again = c.post(f"/v1/projects/{pid}/runs", headers=sauth())  # a second trigger the same day
    assert again.status_code == 409 and again.json()["error"] == "not_eligible" and again.json()["reason_code"] in ("already_ran_today", "daily_cap", "stopping_criteria_met")
    assert len(q(dsn, "SELECT 1 FROM runs WHERE project_id = %s", (pid,))) == 1 and len(calls) == 1  # one pipeline, one run


def test_a_live_run_blocks_the_scheduled_start_and_an_expired_one_is_resumed(ctl, dsn, tmp_path):
    pid = mkproject(ctl)
    c = docker_client(app_for(ctl, pid, tmp_path))
    s = ctl.start_run(Principal("alice"), uuid.UUID(pid), "manual-live-0001", worker_id="other-worker")  # someone else holds the lease
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is False and e["reason_code"] == "run_in_progress"
    assert c.post(f"/v1/projects/{pid}/runs", headers=sauth()).json()["reason_code"] == "run_in_progress"
    assert len(q(dsn, "SELECT 1 FROM runs WHERE project_id = %s", (pid,))) == 1
    q(dsn, "UPDATE runs SET lease_until = clock_timestamp() - interval '1 hour' WHERE project_id = %s", (pid,))  # the worker died: its lease expired
    e = c.get(f"/v1/projects/{pid}/eligibility", headers=sauth()).json()
    assert e["eligible"] is True and e["would_resume"] is True
    app = app_for(ctl, pid, tmp_path)
    r = docker_client(app).post(f"/v1/projects/{pid}/runs", headers=sauth())
    assert r.status_code == 202 and r.json()["run_id"] == str(s.run_id) and r.json()["status"] == "resumed"  # the SAME run continues from its checkpoint
    assert app.state.executor.wait_idle(120)
    assert len(q(dsn, "SELECT 1 FROM runs WHERE project_id = %s", (pid,))) == 1


# ---------------------------------------------------------------- the generated workflow, simulated end to end
def test_the_simulated_workflow_checks_eligibility_then_starts_then_skips_when_ineligible(ctl, dsn, tmp_path):
    pid = mkproject(ctl, target_papers=3, daily_cap=5)
    wf = build(pid)
    app = app_for(ctl, pid, tmp_path)
    c = docker_client(app)
    creds = {CREDENTIAL: f"Bearer {SCHED}"}
    first = simulate(wf, c, creds)
    assert first["trail"] == ["Daily 07:00 Jerusalem", "Check eligibility", "Eligible?", "Start run", "Wait 5 min", "Check run status"]
    assert first["out"]["Start run"]["statusCode"] == 202 and first["out"]["Check run status"]["statusCode"] == 200
    assert app.state.executor.wait_idle(120)
    second = simulate(wf, c, creds)  # the same day again
    assert second["trail"] == ["Daily 07:00 Jerusalem", "Check eligibility", "Eligible?", "Skipped (not eligible)"] and second["out"]["Skipped (not eligible)"]["skipped"]
    assert len(q(dsn, "SELECT 1 FROM runs WHERE project_id = %s", (pid,))) == 1
    wrong = simulate(wf, c, {CREDENTIAL: "Bearer nope"})  # a wrong credential: skipped, nothing started
    assert wrong["trail"][-1] == "Skipped (not eligible)" and wrong["out"]["Skipped (not eligible)"]["reason_code"] == "eligibility_unavailable"
    foreign = simulate(build(str(uuid.uuid4())), c, creds)  # a workflow pointed at another project cannot use this token
    assert foreign["trail"][-1] == "Skipped (not eligible)"
    assert len(q(dsn, "SELECT 1 FROM runs WHERE project_id = %s", (pid,))) == 1
