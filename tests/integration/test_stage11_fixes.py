"""Manual-testing fixes after the first real local cycle. Offline fixtures only: no Ollama, no network, no paid API.
Covers: claim type (background vs finding) and preserved reported context, evaluation origin, model ids in usage, stopping rules, nested metrics."""
import uuid
import psycopg
import pytest
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource, make_candidate
from backend.researchmind.api import create_app
from backend.researchmind.contracts import Claim, Plan, Statement
from backend.researchmind.controller import Controller, Principal, _evaluation_view
from backend.researchmind.errors import StoppingCriteriaMet
from backend.researchmind.llm_dto import AnalysisClaimOut, AnalysisOut, QuantityOut, StatementOut, SynthesisOut
from backend.researchmind.local import build_local_pipeline
from backend.researchmind.pipeline import Pipeline
from .helpers import new_verification
from .test_api import HASHES, PLAN, approve, auth, client, fixture_pipeline, make_project
from .test_controller import OPTS, OWNER, ctl, dsn, q  # noqa: F401  (fixtures)
from .test_local_benchmark import fake_ollama, local_project
from .test_stage5 import MockHttp

pytestmark = pytest.mark.db
BG = "Multi-agent debate improves the reliability of large language models."
RESULT = "PEAR improves accuracy by 8% over the strongest debate baselines on SyntheticMath."
ABSTRACT = f"{BG} {RESULT}"
SCRIPTED = AnalysisOut(depth="L1", summary="s", claims=[
    AnalysisClaimOut(statement=BG, claim_kind="author_report", claim_type="background", evidence=["E1"], quote=BG, context={}, limitations=[], uncertainty="general statement"),
    AnalysisClaimOut(statement=RESULT, claim_kind="author_report", claim_type="empirical_finding", evidence=["E1"], quote=RESULT,
                     context={"dataset": "SyntheticMath", "baseline": "strongest debate baselines"}, limitations=["abstract only"], uncertainty="reported by the authors",
                     quantities=[QuantityOut(name="accuracy gain", value=8, unit="%", raw_text="8%")])])


def typed_pipeline(ctl, **kw):
    cand = [make_candidate("pear", "PEAR", ABSTRACT, doi="10.1/pear")]
    return Pipeline(ctl, FixtureSource(cand, as_source="openalex"), FixtureModel(price_microusd=0, scripts={"analysis": {"PEAR": SCRIPTED}}),
                    estimates={"analysis": 0, "verification": 0, "synthesis": 0}, **kw)


def run(ctl, pipe, pid, key=None):
    return pipe.run_cycle(Principal("alice"), uuid.UUID(str(pid)), key or "run-" + uuid.uuid4().hex, worker_id="t")


@pytest.fixture
def api(ctl):
    return client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: fixture_pipeline(ctl))), ctl


# ---------------------------------------------------------------- background vs empirical, preserved context
def test_background_claims_are_not_reported_as_findings_and_the_reported_context_is_kept(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run(ctl, typed_pipeline(ctl), pid)
    rep = c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).json()
    by_kind = {k: [s for s in rep["statements"] if s["kind"] == k] for k in ("finding", "background", "unclassified_claim")}
    assert [s["text"] for s in by_kind["finding"]] == [RESULT]
    assert [s["text"] for s in by_kind["background"]] == [BG]  # the fixture model labelled BOTH "finding"; code corrected the background one
    assert by_kind["unclassified_claim"] == []
    b = by_kind["finding"][0]["basis"][0]
    assert b["claim_type"] == "empirical_finding" and b["quote"] == RESULT
    assert b["context"] == {"dataset": "SyntheticMath", "baseline": "strongest debate baselines"}
    assert b["quantities"] == ["8% (accuracy gain)"] and b["limitations"] == ["abstract only"] and b["uncertainty"] == "reported by the authors"
    assert by_kind["background"][0]["basis"][0]["context"] == {}  # nothing is invented for a claim that reported no setting
    md = rep["markdown"]
    assert "dataset=SyntheticMath" in md and "baseline=strongest debate baselines" in md and "Background and method statements" in md
    assert md.index("Findings (results of the studies)") < md.index("Background and method statements")


def test_the_context_survives_even_when_the_model_paraphrase_drops_it(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)

    class Paraphraser(FixtureModel):
        def synthesize(self, req):
            out, usage = super().synthesize(req)
            # all the specifics are gone from the model's wording
            return SynthesisOut(statements=[StatementOut(kind=s.kind, text="PEAR is better.", claims=s.claims) for s in out.statements]), usage

    pipe = Pipeline(ctl, FixtureSource([make_candidate("pear", "PEAR", ABSTRACT, doi="10.1/pear")], as_source="openalex"),
                    Paraphraser(price_microusd=0, scripts={"analysis": {"PEAR": SCRIPTED}}), estimates={"analysis": 0, "verification": 0, "synthesis": 0})
    run(ctl, pipe, pid)
    stmt = next(s for s in c.get(f"/v1/projects/{pid}/reports/latest", headers=auth()).json()["statements"] if s["kind"] == "finding")
    assert stmt["text"] == "PEAR is better." and stmt["basis"][0]["context"]["dataset"] == "SyntheticMath" and "8%" in stmt["basis"][0]["quote"]


def test_a_finding_must_cite_only_empirical_claims_and_untyped_claims_are_never_promoted():
    from uuid import uuid4
    mk = lambda t: Claim(claim_id=uuid4(), paper_id=uuid4(), statement="s", claim_kind="author_report", claim_type=t, evidence_ids=[uuid4()], context={}, limitations=[], uncertainty="u", quote="q")
    emp, bg, meth, old = mk("empirical_finding"), mk("background"), mk("method_contribution"), mk("unclassified")
    claims = {x.claim_id: x for x in (emp, bg, meth, old)}
    cite = lambda *cs: [__import__("backend.researchmind.contracts", fromlist=["Citation"]).Citation(claim_id=x.claim_id, verification_id=uuid4(), evidence_id=x.evidence_ids[0]) for x in cs]
    kinds = lambda *cs: Pipeline._typed([Statement(kind="finding", text="t", citations=cite(*cs))], claims)[0].kind
    assert kinds(emp) == "finding"
    assert kinds(bg) == "background" and kinds(meth) == "background"
    assert kinds(old) == "unclassified_claim"
    assert kinds(emp, bg) == "background"        # one background claim in the statement: it is not a pure result
    assert kinds(emp, old) == "unclassified_claim"  # one claim of unknown type: not promoted


def test_claims_stored_before_the_migration_read_as_unclassified_and_keep_their_data(api, dsn):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid)  # claims written by the current code are typed
    paper = q(dsn, "SELECT paper_id FROM papers WHERE project_id = %s AND status = 'analyzed' LIMIT 1", (pid,))[0]["paper_id"]
    eid = q(dsn, "SELECT evidence_id FROM evidence WHERE project_id = %s AND paper_id = %s LIMIT 1", (pid, paper))[0]["evidence_id"]
    cid = uuid.uuid4()
    with psycopg.connect(dsn + OPTS) as conn:  # exactly what a pre-migration writer did: no claim_type column in the INSERT
        conn.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty) VALUES (%s, %s, %s, 'legacy', 'author_report', '{}', 'q', 'u')", (pid, paper, cid))
        conn.execute("INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)", (pid, paper, cid, eid))
    d = c.get(f"/v1/projects/{pid}/claims/{cid}", headers=auth()).json()
    assert d["claim_type"] == "unclassified" and d["statement"] == "legacy"
    assert {r["t"] for r in q(dsn, "SELECT DISTINCT claim_type AS t FROM claims WHERE project_id = %s", (pid,))} == {"empirical_finding", "unclassified"}


# ---------------------------------------------------------------- evaluation origin
def test_a_local_pipeline_records_its_evaluation_as_live_and_the_fixture_one_as_fixture(ctl, dsn):
    pid = local_project(ctl)
    build_local_pipeline(ctl, {}, transport=fake_ollama()[0], http=MockHttp()).run_cycle(OWNER, pid, "k-live", worker_id="w")
    row = q(dsn, "SELECT mode, limitations FROM evaluation_results WHERE project_id = %s", (pid,))[0]
    assert row["mode"] == "live" and not any("synthetic" in x.lower() for x in row["limitations"])
    pid2 = ctl.create_project(OWNER, "fx", Plan(**{**PLAN, "approved_sources": ["fixture"], "budget_microusd": 0}))
    ctl.approve_plan(OWNER, pid2, 1, approve=True)
    Pipeline(ctl, FixtureSource(), FixtureModel(price_microusd=0), estimates={"analysis": 0, "verification": 0, "synthesis": 0}).run_cycle(OWNER, pid2, "k-fx", worker_id="w")
    assert q(dsn, "SELECT mode FROM evaluation_results WHERE project_id = %s", (pid2,))[0]["mode"] == "fixture"


def test_an_old_fixture_labelled_evaluation_from_a_real_model_is_shown_as_live_without_changing_the_record():
    stored = {"mode": "fixture", "metrics": [{"name": "m", "value": 1.0, "unit": "claims", "sample_size": 1, "limitation": None}],
              "limitations": ["Fixture run on synthetic data: not evidence about real literature.", "Operational counts only."]}
    v = _evaluation_view(dict(stored), ["qwen2.5:7b"])
    assert v["mode"] == "fixture" and v["display_mode"] == "live" and "qwen2.5:7b" in v["note"]
    assert v["limitations"] == ["Operational counts only."]
    f = _evaluation_view(dict(stored), ["fixture-model-1"])
    assert f["display_mode"] == "fixture" and f["note"] is None and len(f["limitations"]) == 2
    assert _evaluation_view(None, []) is None


# ---------------------------------------------------------------- model ids
def test_usage_and_activity_name_the_actual_model_and_code_roles_say_no_model(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid)
    act = c.get(f"/v1/projects/{pid}/activity", headers=auth()).json()["tasks"]
    assert {t["model_id"] for t in act if t["agent"] in ("analysis", "verification", "synthesis")} == {"fixture-model-1"}
    assert all(t["model_call"] for t in act if t["agent"] in ("analysis", "verification", "synthesis"))
    assert all(t["model_id"] is None and t["model_call"] is False for t in act if t["agent"] in ("research", "critic", "evaluation"))
    recorded = q(ctl.dsn, "SELECT DISTINCT model_id AS m FROM usage_events u JOIN tasks t USING (project_id, task_id) WHERE project_id = %s AND agent_id = 'analysis'", (pid,))
    assert [r["m"] for r in recorded] == ["fixture-model-1"]  # recorded in usage_events itself, not only derived
    m = c.get(f"/v1/projects/{pid}/metrics", headers=auth()).json()
    assert m["usage"]["models"] == ["fixture-model-1"]


def test_old_usage_rows_without_a_model_id_still_show_the_planned_model(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid)
    import psycopg
    with psycopg.connect(ctl.dsn) as conn:  # simulate the earlier writer that left usage_events.model_id NULL
        conn.execute("SET search_path TO researchmind")
        conn.execute("ALTER TABLE usage_events DISABLE TRIGGER USER")
        conn.execute("UPDATE usage_events SET model_id = NULL WHERE project_id = %s", (pid,))
        conn.execute("ALTER TABLE usage_events ENABLE TRIGGER USER")
        conn.commit()
    act = c.get(f"/v1/projects/{pid}/activity", headers=auth()).json()["tasks"]
    assert {t["model_id"] for t in act if t["agent"] == "analysis"} == {"fixture-model-1"}


# ---------------------------------------------------------------- nested metrics are structured, not opaque
def test_the_evaluation_is_served_as_typed_metrics_with_an_origin(api):
    c, ctl = api
    pid = make_project(c)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid)
    ev = c.get(f"/v1/projects/{pid}/metrics", headers=auth()).json()["latest_evaluation"]
    assert ev["mode"] == ev["display_mode"] == "fixture" and ev["models"] == ["fixture-model-1"]
    assert all(set(m) == {"name", "value", "unit", "sample_size", "limitation"} for m in ev["metrics"])
    assert {m["name"] for m in ev["metrics"]} >= {"current_pass_claims", "stale_relations"}


# ---------------------------------------------------------------- stopping criteria
ONE = {**PLAN, "target_papers": 1, "stopping_criteria": ["One verified paper"]}


def test_a_run_is_refused_once_the_target_is_met_and_nothing_is_unfinished(api):
    c, ctl = api
    pid = make_project(c, plan=ONE)
    approve(c, pid)
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["runs_needed"] is True and st["verified_papers"] == 0 and st["target_papers"] == 1 and st["criteria"] == ["One verified paper"]
    run(ctl, fixture_pipeline(ctl), pid, key="first-run-0001")
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["target_met"] and st["unfinished"] == [] and st["runs_needed"] is False and "Approve a plan version with a higher target" in st["reason"]
    assert st["enforced"] == ["target_papers"] and "written stopping criteria" in st["note"]
    with pytest.raises(StoppingCriteriaMet):
        ctl.start_run(Principal("alice"), uuid.UUID(pid), "second-run-0001", worker_id="t")
    r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="second-run-0002"))
    assert r.status_code == 409 and r.json() == {"error": "stopping_criteria_met"}
    assert len(c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"]) == 1  # no second run was created
    # a retry of the FIRST request still answers with the run that already exists
    again = ctl.start_run(Principal("alice"), uuid.UUID(pid), "first-run-0001", worker_id="t")
    assert again.status == "duplicate_completed"


def test_approving_a_higher_target_reopens_runs(api):
    c, ctl = api
    pid = make_project(c, plan=ONE)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid, key="first-run-0003")
    assert c.post(f"/v1/projects/{pid}/runs", headers=auth(key="blocked-run-001")).status_code == 409
    r = c.post(f"/v1/projects/{pid}/plan-versions", json={**PLAN, "target_papers": 3}, headers=auth(key="propose-3-papers"))
    assert r.status_code == 201
    c.post(f"/v1/projects/{pid}/plan-versions/2/decision", json={"approve": True}, headers=auth(key="approve-3-papers"))
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["target_papers"] == 3 and st["runs_needed"] is True
    assert c.post(f"/v1/projects/{pid}/runs", headers=auth(key="allowed-run-001")).status_code == 202


def test_an_out_of_date_report_counts_as_unfinished_so_a_run_is_still_allowed(api, dsn):
    c, ctl = api
    pid = make_project(c, plan=ONE)
    approve(c, pid)
    run(ctl, fixture_pipeline(ctl), pid, key="first-run-0004")
    assert c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]["runs_needed"] is False
    row = q(dsn, "SELECT c.claim_id, ce.evidence_id, (SELECT run_id FROM runs WHERE project_id = c.project_id LIMIT 1) AS run_id FROM claims c "
                 "JOIN claim_evidence ce USING (project_id, claim_id) WHERE c.project_id = %s LIMIT 1", (pid,))[0]
    with psycopg.connect(dsn + OPTS) as conn:  # a claim is re-verified after the report was written
        new_verification(conn, pid, row["claim_id"], row["run_id"], row["evidence_id"])
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["target_met"] is True and st["unfinished"] == ["the report is missing or out of date"] and st["runs_needed"] is True
    assert c.post(f"/v1/projects/{pid}/runs", headers=auth(key="refresh-run-0001")).status_code == 202
