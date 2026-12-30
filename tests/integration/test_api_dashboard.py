"""Stage 11: the read endpoints behind the dashboard, the fixture-demo labeling and the demo seed. Offline and free."""
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
import pytest
from backend.researchmind.api import DISCLOSURES, create_app
from backend.researchmind.controller import Principal
from backend.researchmind.demo import DEMO_TITLE, DEMO_USER, demo_pipeline, seed_demo
from .test_api import HASHES, PLAN, TOK_A, TOK_B, approve, auth, client, fixture_pipeline, make_project
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def api(ctl):
    return client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: fixture_pipeline(ctl))), ctl


def run_to_completion(ctl, pid):
    fixture_pipeline(ctl).run_cycle(Principal("alice"), uuid.UUID(pid), "run-" + uuid.uuid4().hex, worker_id="t")


def test_meta_is_public_and_labels_the_mode(ctl):
    local = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None))
    demo = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, mode="fixture_demo"))
    m = local.get("/v1/meta").json()
    assert m["mode"] == "local" and m["local_only"] is True
    d = demo.get("/v1/meta").json()
    assert d["mode"] == "fixture_demo" and "fixture" in d["label"].lower() and "synthetic" in d["label"].lower()
    with pytest.raises(ValueError):
        create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None, mode="anything-else")


def test_project_list_is_owner_scoped_and_needs_a_token(api):
    c, _ = api
    a = make_project(c)
    b = make_project(c, tok=TOK_B)
    assert c.get("/v1/projects").status_code == 401
    mine = [p["project_id"] for p in c.get("/v1/projects", headers=auth(TOK_A)).json()["projects"]]
    theirs = [p["project_id"] for p in c.get("/v1/projects", headers=auth(TOK_B)).json()["projects"]]
    assert a in mine and b not in mine
    assert b in theirs and a not in theirs


def test_plan_versions_report_pending_then_approved_then_rejected(api):
    c, _ = api
    pid = make_project(c)
    v = c.get(f"/v1/projects/{pid}/plan-versions", headers=auth()).json()["versions"]
    assert [x["state"] for x in v] == ["pending"] and v[0]["approved_by"] is None
    approve(c, pid)
    v = c.get(f"/v1/projects/{pid}/plan-versions", headers=auth()).json()["versions"]
    assert v[0]["state"] == "approved" and v[0]["approved_by"] == "alice" and v[0]["approved_at"]
    r = c.post(f"/v1/projects/{pid}/plan-versions", json={**PLAN, "question": "Q2"}, headers=auth(key="propose-" + pid))
    assert r.status_code == 201, r.text
    c.post(f"/v1/projects/{pid}/plan-versions/2/decision", json={"approve": False}, headers=auth(key="reject-" + pid))
    states = {x["version"]: x["state"] for x in c.get(f"/v1/projects/{pid}/plan-versions", headers=auth()).json()["versions"]}
    assert states == {1: "approved", 2: "rejected"}


def test_runs_activity_claims_and_contradictions_before_any_run_are_empty_not_invented(api):
    c, _ = api
    pid = make_project(c)
    approve(c, pid)
    assert c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"] == []
    act = c.get(f"/v1/projects/{pid}/activity", headers=auth()).json()
    assert act == {"by_agent": {}, "tasks": [], "truncated": False}
    con = c.get(f"/v1/projects/{pid}/contradictions", headers=auth()).json()
    assert con["items"] == [] and con["disclosures"] == list(DISCLOSURES)
    assert c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).status_code == 404


def test_after_a_run_activity_runs_and_claim_detail_come_from_the_database(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run_to_completion(ctl, pid)
    runs = c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"]
    assert len(runs) == 1 and runs[0]["status"] in ("committed", "partial") and runs[0]["plan_version"] == 1
    act = c.get(f"/v1/projects/{pid}/activity", headers=auth()).json()
    assert act["tasks"] and set(act["by_agent"]) >= {"research", "analysis"}
    assert all(t["actual_microusd"] in (0, None) for t in act["tasks"])  # fixture runs cost nothing; unknown stays null
    rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).json()
    cite = next(s["citations"][0] for s in rep["statements"] if s["citations"])
    d = c.get(f"/v1/projects/{pid}/claims/{cite['claim_id']}", headers=auth()).json()
    assert d["quote"] and d["paper"]["title"] and d["evidence"] and d["verification"]["verdict"] == "PASS"
    assert cite["evidence_id"] in {e["evidence_id"] for e in d["evidence"]}


def test_claims_and_everything_else_are_invisible_to_other_users_and_missing_ids_look_the_same(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run_to_completion(ctl, pid)
    rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).json()
    claim = next(s["citations"][0]["claim_id"] for s in rep["statements"] if s["citations"])
    ghost = str(uuid.uuid4())
    for path in ("", "/runs", "/activity", "/contradictions", "/plan-versions", f"/claims/{claim}"):
        other = c.get(f"/v1/projects/{pid}{path}", headers=auth(TOK_B))
        missing = c.get(f"/v1/projects/{ghost}{path}", headers=auth(TOK_A))
        assert other.status_code == missing.status_code == 404 and other.json() == missing.json(), path
    assert c.get(f"/v1/projects/{pid}/claims/{ghost}", headers=auth()).status_code == 404
    assert c.get(f"/v1/projects/{pid}/claims/not-a-uuid", headers=auth()).status_code in (404, 422)


def test_seeded_demo_is_labeled_idempotent_and_shows_a_candidate_contradiction(ctl):
    pid = seed_demo(ctl)
    assert seed_demo(ctl) == pid  # idempotent: no second demo project
    assert DEMO_TITLE.startswith("[FIXTURE DEMO]")
    c = client(create_app(ctl, token_hashes={__import__("hashlib").sha256(b"demo-token-1234").hexdigest(): DEMO_USER}, pipeline_factory=lambda: demo_pipeline(ctl), mode="fixture_demo"))
    h = {"Authorization": "Bearer demo-token-1234"}
    projects = c.get("/v1/projects", headers=h).json()["projects"]
    assert DEMO_TITLE in [p["title"] for p in projects]
    con = c.get(f"/v1/projects/{pid}/contradictions", headers=h).json()["items"]
    assert con and con[0]["label"] == "candidate_contradiction"
    assert con[0]["decision"] in (None, "needs_human_review")
    assert con[0]["left"]["statement"] != con[0]["right"]["statement"]
    texts = " ".join(s["statement"] + s["paper"]["title"] for s in (con[0]["left"], con[0]["right"]))
    assert "SYNTHETIC" in texts
    m = c.get(f"/v1/projects/{pid}/metrics", headers=h).json()
    assert m["usage"]["actual_microusd"] == 0
    assert "INDEPENDENT_REPLICATION" not in m["relations"]["current_by_type"]  # raw internal labels are never exposed
    assert m["disclosures"] == list(DISCLOSURES)


def test_the_demo_and_real_databases_are_separate_by_name():
    from backend.researchmind import settings
    assert settings.dsn("researchmind_v21_demo") != settings.dsn("researchmind_v21")
    port = settings.db_port()  # configurable (.env RM_DB_PORT); the default port 5432 belongs to other projects and is refused
    assert port != 5432 and f"port={port} " in settings.dsn("researchmind_v21_demo")


@pytest.mark.skipif(not (ROOT / "frontend" / "node_modules").is_dir() or not shutil.which("npx"), reason="run `npm install` in frontend/ to enable")
def test_frontend_client_and_ui_work_against_the_real_api():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_dashboard_integration.py")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]


# ---------------------------------------------------------------- manual-testing regressions (demo data)
def _demo_client(ctl):
    pid = seed_demo(ctl)
    import hashlib
    c = client(create_app(ctl, token_hashes={hashlib.sha256(b"demo-token-1234").hexdigest(): DEMO_USER}, pipeline_factory=lambda: demo_pipeline(ctl), mode="fixture_demo"))
    return c, pid, {"Authorization": "Bearer demo-token-1234"}


def test_project_status_returns_the_real_title_not_null(ctl):
    c, pid, h = _demo_client(ctl)
    assert c.get(f"/v1/projects/{pid}", headers=h).json()["title"] == DEMO_TITLE
    assert [p["title"] for p in c.get("/v1/projects", headers=h).json()["projects"] if p["project_id"] == pid] == [DEMO_TITLE]


def test_the_demos_duplicate_worded_pairs_are_one_contradiction_that_keeps_every_claim_and_paper(ctl):
    c, pid, h = _demo_client(ctl)
    items = c.get(f"/v1/projects/{pid}/contradictions", headers=h).json()["items"]
    assert len(items) == 1, [i["left"]["statement"] + " <> " + i["right"]["statement"] for i in items]
    it = items[0]
    assert len(it["relation_ids"]) == 2 and it["relation_id"] in it["relation_ids"]
    sides = {s: it[s] for s in ("left", "right")}
    counts = sorted(len(s["claims"]) for s in sides.values())
    assert counts == [1, 2]  # "worsens 5%" once; "improves 8%" reported by TWO papers: both kept
    for s in sides.values():
        assert {c_["claim_id"] for c_ in s["claims"]} >= {s["claim_id"]}
        assert all(c_["quote"] and c_["paper"]["title"] and "limitations" in c_ for c_ in s["claims"])
    improves = next(s for s in sides.values() if len(s["claims"]) == 2)
    assert len({c_["paper"]["paper_id"] for c_ in improves["claims"]}) == 2  # two distinct papers, not collapsed into one
    assert {d["relation_id"] for d in it["decisions"]} == set(it["relation_ids"])  # every debate decision is still listed
    assert it["decision"] == "needs_human_review"


def test_the_canonical_pair_id_is_orientation_independent_and_groups_only_identical_content():
    from uuid import UUID
    from backend.researchmind.relations import claim_content_key, group_contradictions
    ids = [UUID(int=i) for i in range(1, 6)]
    a1, a2, b, c, d = ids
    key = {a1: claim_content_key("Voting  improves 8%", {"locator": "abstract"}), a2: claim_content_key("voting improves 8%", {"locator": "abstract"}),
           b: claim_content_key("Voting worsens 5%", {"locator": "abstract"}), c: claim_content_key("Voting improves 8%", {"locator": "abstract", "dataset": "MATH"}),
           d: claim_content_key("Voting worsens 5%", {"locator": "abstract"})}
    fwd = group_contradictions([("r1", a1, b), ("r2", a2, d)], key.get)
    rev = group_contradictions([("r1", b, a1), ("r2", d, a2)], key.get)
    assert len(fwd) == 1 and fwd == rev and fwd[0].pair_id == f"{a1}:{b}"
    assert len(fwd[0].left_claims) == 2 and len(fwd[0].right_claims) == 2 and fwd[0].relation_ids == ["r1", "r2"]
    # same sentence with a DIFFERENT context is a different finding: never grouped
    assert len(group_contradictions([("r1", a1, b), ("r3", c, b)], key.get)) == 2


def test_the_report_states_the_demo_contradiction_once_and_still_cites_every_claim_and_limitation(ctl):
    c, pid, h = _demo_client(ctl)
    rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=h).json()
    div = [s for s in rep["statements"] if s["kind"] == "divergent_finding"]
    assert len(div) == 1
    findings = [s for s in rep["statements"] if s["kind"] == "finding"]
    cited_in_findings = {x["claim_id"] for s in findings for x in s["citations"]}
    assert {x["claim_id"] for x in div[0]["citations"]} <= cited_in_findings and len({x["claim_id"] for x in div[0]["citations"]}) == 3
    con = c.get(f"/v1/projects/{pid}/contradictions", headers=h).json()["items"][0]
    ids = {x["claim_id"] for s in (con["left"], con["right"]) for x in s["claims"]}
    assert ids == {x["claim_id"] for x in div[0]["citations"]}  # the report and the contradiction view cite the same claims
    assert "Majority voting" in div[0]["text"]
