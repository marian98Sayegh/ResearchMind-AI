"""Stage 5: live-capable adapters (mock transports only), trusted usage, reservation-free cache hits, budget-pause recovery, pilot guard.
No network, no keys, no cost: every provider and source here is a mock."""
import ast
import json
import re
from uuid import uuid4
import psycopg
import pytest
from backend.researchmind.adapters import CompositeSource
from backend.researchmind.adapters.arxiv import ArxivSource
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource
from backend.researchmind.adapters.http import AllowlistedHttp
from backend.researchmind.adapters.llm import LLMProvider, Prices, cost_microusd
from backend.researchmind.adapters.openalex import OpenAlexSource
from backend.researchmind.contracts import Agent, Plan, Usage
from backend.researchmind.errors import InvalidState, InvalidTask, Unauthorized
from backend.researchmind.pilot import PilotRefused, assert_pilot_plan, build_live_pipeline
from backend.researchmind.pipeline import Pipeline
from backend.researchmind.ports import AnalysisRequest, HttpResponse, ModelOutputError, SourceError, TransportReply
from .test_controller import OPTS, PLAN, OWNER, claim_one, ctl, dsn, q, result_for, seed, spec, start  # noqa: F401
from .test_pipeline import SCRIPTS, EVIL, budget, n

pytestmark = pytest.mark.db

OA = {"results": [
    {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.5/x", "title": "Alpha", "publication_year": 2024, "type": "article",
     "authorships": [{"author": {"display_name": "A B"}}], "abstract_inverted_index": {"Accuracy": [0], "rose": [1], "from": [2], "70%": [3], "to": [4], "80%.": [5]},
     "primary_location": {"landing_page_url": "https://j.example/alpha", "source": {"type": "journal"}}},
    {"id": "https://openalex.org/W2", "title": "Beta without abstract", "type": "preprint", "abstract_inverted_index": None, "primary_location": None},
    {"id": "https://openalex.org/W3", "title": ""}]}
ARXIV = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry><id>http://arxiv.org/abs/2401.00001v2</id>'
         '<title>Gamma\n title</title><summary> Mortality fell by 12%. </summary><published>2024-01-02T00:00:00Z</published>'
         '<author><name>C D</name></author><arxiv:doi>10.5/y</arxiv:doi></entry></feed>')


class MockHttp:
    def __init__(self, oa=OA, arxiv=ARXIV, status=200):
        self.oa, self.arxiv, self.status, self.calls = oa, arxiv, status, []

    def get(self, url, *, params, headers=None):
        self.calls.append((url, params))
        body = json.dumps(self.oa) if "openalex" in url else self.arxiv
        return HttpResponse(self.status, body if self.status == 200 else "")


class MockTransport:
    """Plays the provider: reads the prompt the way a model would and answers in JSON. Token counts are fixed provider metadata."""
    def __init__(self, in_tokens=1000, out_tokens=200, extra=None):
        self.calls, self.in_tokens, self.out_tokens, self.extra = [], in_tokens, out_tokens, extra or {}

    def complete(self, *, model, system, user, max_tokens, schema=None):
        self.calls.append((model, max_tokens))
        if system.startswith("You extract"):
            claims = []
            for h, text in re.findall(r'<evidence id="(E\d+)"[^>]*>\n(.*?)\n</evidence>', user, re.S):
                for sent in re.split(r"(?<=\.)\s+", text):
                    if re.search(r"\d", sent):
                        claims.append(dict(statement=sent, claim_kind="author_report", claim_type="empirical_finding", evidence=[h], quote=sent, context={}, limitations=[], uncertainty="abstract only"))
            body = dict(depth="L1", summary="s", claims=claims)
        elif system.startswith("You judge"):
            items = [dict(claim=h, verdict="PASS", evidence=ast.literal_eval(ev), rationale="quote present")
                     for h, ev in re.findall(r'(C\d+): statement=".*?" quote=".*?" evidence=(\[.*?\])', user)]
            body = dict(items=items)
        else:
            body = dict(statements=[dict(kind="finding", text=t, claims=[h]) for h, t in re.findall(r"^(C\d+): (.+)$", user, re.M)])
        return TransportReply("Here you go:\n```json\n" + json.dumps(body | self.extra) + "\n```", self.in_tokens, self.out_tokens, 12)


ENV = {"RM_PILOT_CAP_MICROUSD": "500000", "RM_MODEL_ID": "mock-model", "RM_PRICE_IN_MICROUSD_PER_MTOK": "2000000", "RM_PRICE_OUT_MICROUSD_PER_MTOK": "10000000"}


# ================================================================ adapters (no database)
def test_openalex_maps_works_to_candidates_and_skips_malformed_records():
    http = MockHttp()
    got = OpenAlexSource(http, mailto="x@example.test").search("accuracy", limit=5)
    assert [c.title for c in got] == ["Alpha", "Beta without abstract"]
    a, b = got
    assert (a.access_level, a.publication_type, a.doi, a.evidence[0].content) == ("E1", "peer_reviewed", "https://doi.org/10.5/x", "Accuracy rose from 70% to 80%.")
    assert (b.access_level, b.publication_type, b.evidence) == ("E0", "preprint", [])
    assert a.paper_id == OpenAlexSource(MockHttp()).search("accuracy", limit=5)[0].paper_id      # deterministic ids
    url, params = http.calls[0]
    assert url.startswith("https://api.openalex.org/") and params["per-page"] == 5 and params["mailto"] == "x@example.test"
    with pytest.raises(SourceError):
        OpenAlexSource(MockHttp(status=503)).search("q", limit=1)


def test_openalex_rejects_unexpected_json():
    class Bad(MockHttp):
        def get(self, url, *, params, headers=None):
            return HttpResponse(200, "<html>not json</html>")
    with pytest.raises(SourceError):
        OpenAlexSource(Bad()).search("q", limit=1)


def test_arxiv_maps_entries_and_refuses_entity_declarations():
    (c,) = ArxivSource(MockHttp()).search("mortality", limit=3)
    assert (c.title, c.source_record_id, c.publication_type, c.doi, c.publication_year) == ("Gamma title", "2401.00001", "preprint", "10.5/y", 2024)
    assert c.evidence[0].content == "Mortality fell by 12%."
    bomb = '<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY a "aaaa">]><feed xmlns="http://www.w3.org/2005/Atom"/>'
    with pytest.raises(SourceError, match="DTD"):
        ArxivSource(MockHttp(arxiv=bomb)).search("q", limit=1)
    with pytest.raises(SourceError):
        ArxivSource(MockHttp(arxiv="<feed")).search("q", limit=1)


def test_allowlisted_http_refuses_before_any_io_and_composite_splits_the_limit():
    http = AllowlistedHttp({"api.openalex.org"})
    for url in ("http://api.openalex.org/works", "https://evil.example/works", "https://api.openalex.org.evil.example/x"):
        with pytest.raises(SourceError, match="allowlisted"):
            http.get(url, params={})
    seen = []

    class S:
        def __init__(self, fail=False):
            self.fail = fail

        def search(self, query, *, limit):
            seen.append(limit)
            if self.fail:
                raise SourceError("down")
            return []
    CompositeSource([S(), S()]).search("q", limit=5)
    assert seen == [3, 3]
    with pytest.raises(SourceError):                                           # no silent partial coverage
        CompositeSource([S(), S(fail=True)]).search("q", limit=4)


def test_usage_is_measured_by_code_never_written_by_the_model():
    prices = Prices(2_000_000, 10_000_000)
    req = AnalysisRequest("T", {"E1": "Rose by 5%."}, "p")
    ok = LLMProvider(MockTransport(1000, 500), "m", prices).analyze(req)[1]
    assert (ok.actual_microusd, ok.input_tokens, ok.output_tokens, ok.model_id) == (7000, 1000, 500, "m")
    assert cost_microusd(prices, 1, 1) == 12 and cost_microusd(None, 10, 10) is None and cost_microusd(prices, None, 10) is None
    assert LLMProvider(MockTransport(), "m", None).analyze(req)[1].actual_microusd is None     # no price table -> unknown, not zero
    forged = MockTransport(1000, 500, extra={"usage": {"actual_microusd": 0}})                 # model tries to report a $0 cost
    with pytest.raises(ModelOutputError) as e:
        LLMProvider(forged, "m", prices).analyze(req)
    assert e.value.usage.actual_microusd == 7000                                               # the real, measured cost is still carried
    class Garbage(MockTransport):
        def complete(self, **kw):
            return TransportReply("no json at all", 10, 10, 1)
    with pytest.raises(ModelOutputError):
        LLMProvider(Garbage(), "m", prices).analyze(req)


# ================================================================ controller: trusted usage
def test_a_role_cannot_report_usage_or_use_another_models_usage(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    ctl.enqueue_task(h, spec(model_id="model-a"))
    t = claim_one(ctl, h)
    with pytest.raises(InvalidTask, match="trusted application code"):
        ctl.complete_task(h, t, result_for(t).model_copy(update={"usage": Usage(actual_microusd=0)}))
    with pytest.raises(InvalidTask, match="different model"):
        ctl.complete_task(h, t, result_for(t), usage=Usage(model_id="model-b", actual_microusd=5))
    ctl.complete_task(h, t, result_for(t), usage=Usage(model_id="model-a", actual_microusd=5))
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 5


# ================================================================ cache hits without reservations
def _copy_cache(dsn, src, dst, corrupt_agent=None):
    q(dsn, "INSERT INTO result_cache (project_id, cache_key, task_type, agent_id, evidence_hash, model_id, instruction_version, output_schema_version, output, expires_at) "
           "SELECT %s, cache_key, task_type, agent_id, evidence_hash, model_id, instruction_version, output_schema_version, output, expires_at "
           "FROM result_cache WHERE project_id = %s", (dst, src))
    if corrupt_agent:
        q(dsn, "UPDATE result_cache SET output = '{\"junk\": 1}' WHERE project_id = %s AND agent_id = %s", (dst, corrupt_agent))


def test_validated_cache_hits_need_no_reservation_and_invalid_entries_do(ctl, dsn):
    pid, src, mdl = seed(dsn), FixtureSource(), FixtureModel(scripts=SCRIPTS)
    Pipeline(ctl, src, mdl).run_cycle(OWNER, pid, "k1", worker_id="w")
    # B: same papers, cache copied -> analysis and verification are fully cached; budget fits synthesis only
    b = seed(dsn, budget=5000)
    _copy_cache(dsn, pid, b)
    mb = FixtureModel(scripts=SCRIPTS)
    res = Pipeline(ctl, FixtureSource(), mb).run_cycle(OWNER, b, "k1", worker_id="w")
    assert res.final_status == "committed" and dict(mb.calls) == {"synthesize": 1}
    reserved = q(dsn, "SELECT t.agent_id, max(u.reservation_microusd) AS m FROM usage_events u JOIN tasks t ON t.task_id = u.task_id "
                      "WHERE u.project_id = %s GROUP BY t.agent_id", (b,))
    assert {r["agent_id"]: r["m"] for r in reserved} == {"research": 0, "analysis": 0, "verification": 0, "synthesis": 5000, "evaluation": 0}
    assert budget(dsn, b)["confirmed_spend_microusd"] == 2000
    # C: analysis entries are corrupt -> not validated hits -> real reservations and real model calls
    c = seed(dsn)
    _copy_cache(dsn, pid, c, corrupt_agent="analysis")
    mc = FixtureModel(scripts=SCRIPTS)
    Pipeline(ctl, FixtureSource(), mc).run_cycle(OWNER, c, "k1", worker_id="w")
    assert mc.calls["analyze"] == 3
    assert q(dsn, "SELECT min(u.reservation_microusd) AS m FROM usage_events u JOIN tasks t ON t.task_id = u.task_id "
                  "WHERE u.project_id = %s AND t.agent_id = 'analysis'", (c,))[0]["m"] == 5000


def test_no_provider_call_without_a_reservation_if_the_cache_entry_vanishes(ctl, dsn):
    pid = seed(dsn)
    Pipeline(ctl, FixtureSource(), FixtureModel(scripts=SCRIPTS)).run_cycle(OWNER, pid, "k1", worker_id="w")
    b = seed(dsn, budget=1_000_000)
    _copy_cache(dsn, pid, b)
    mb = FixtureModel(scripts=SCRIPTS)
    pipe = Pipeline(ctl, FixtureSource(), mb)
    real = ctl.claim_tasks

    def claim_then_evict(h):                                                   # planned as hits (reserved 0); entries vanish before execution
        got = real(h)
        if any(t.agent_id is Agent.ANALYSIS for t in got.tasks):
            q(dsn, "DELETE FROM result_cache WHERE project_id = %s AND agent_id IN ('analysis', 'verification')", (b,))
        return got
    ctl.claim_tasks = claim_then_evict
    res = pipe.run_cycle(OWNER, b, "k1", worker_id="w")
    ctl.claim_tasks = real
    assert mb.calls["analyze"] == 0                                            # guarded: nothing was reserved, so nothing was called
    assert res.final_status == "partial" and res.task_counts.get("failed")
    assert budget(dsn, b)["confirmed_spend_microusd"] == 0


# ================================================================ owner recovery from a budget pause
def test_owner_can_resume_a_budget_pause_only_with_approved_headroom(ctl, dsn):
    pid = seed(dsn, budget=7000)
    mdl = FixtureModel(scripts=SCRIPTS)
    pipe = Pipeline(ctl, FixtureSource(), mdl)
    assert pipe.run_cycle(OWNER, pid, "k1", worker_id="w").blocked_reason == "budget"
    assert q(dsn, "SELECT status FROM projects WHERE project_id = %s", (pid,))[0]["status"] == "PAUSED_BUDGET"
    with pytest.raises(InvalidState, match="PAUSED_BUDGET"):               # paused projects cannot start runs
        ctl.start_run(OWNER, pid, "k2", worker_id="w")
    with pytest.raises(Unauthorized):
        ctl.resume_project(EVIL, pid)
    with pytest.raises(InvalidState, match="not paused"):
        ctl.resume_project(OWNER, seed(dsn))
    q(dsn, "UPDATE budget_accounts SET ceiling_microusd = reserved_microusd + confirmed_spend_microusd WHERE project_id = %s", (pid,))
    with pytest.raises(InvalidState, match="headroom"):                        # resuming does not conjure money
        ctl.resume_project(OWNER, pid)
    v = ctl.propose_plan_version(OWNER, pid, Plan(**(PLAN | {"budget_microusd": 200_000})))
    ctl.approve_plan(OWNER, pid, v, approve=True)                              # the owner raises the ceiling explicitly
    assert ctl.resume_project(OWNER, pid, note="raised cap") == "ACTIVE"
    assert q(dsn, "SELECT approved, note FROM approval_events WHERE project_id = %s AND event_kind = 'limit_extension'", (pid,)) == [{"approved": True, "note": "raised cap"}]
    done = pipe.run_cycle(OWNER, pid, "k2", worker_id="w")
    assert done.final_status == "committed" and done.stages[0] == "analysis"   # restored from the checkpoint
    assert mdl.calls["analyze"] == 3 and n(dsn, "paper_analyses", pid) == 3    # no repeated work


# ================================================================ pilot wiring (mocks only)
def test_pilot_plan_limits():
    base = PLAN | {"approved_sources": ["openalex", "arxiv"], "target_papers": 5, "budget_microusd": 100_000, "max_concurrency": 1}
    assert_pilot_plan(Plan(**base), 500_000)
    for change in ({"budget_microusd": 600_000}, {"budget_microusd": 0}, {"target_papers": 11}, {"max_concurrency": 2}, {"approved_sources": ["openalex", "scopus"]}):
        with pytest.raises(PilotRefused):
            assert_pilot_plan(Plan(**(base | change)), 500_000)
    for missing in ENV:
        with pytest.raises(PilotRefused, match=missing):
            build_live_pipeline(None, {k: v for k, v in ENV.items() if k != missing}, transport=MockTransport(), source=FixtureSource())


def test_pilot_refuses_a_non_pilot_plan_before_touching_any_source_or_provider(ctl, dsn):
    pid, src, tr = seed(dsn), FixtureSource(), MockTransport()
    pipe = build_live_pipeline(ctl, ENV, transport=tr, source=src)             # the seeded plan uses the 'fixture' source: not a pilot source
    with pytest.raises(PilotRefused):
        pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    assert (src.calls, tr.calls) == (0, [])
    assert q(dsn, "SELECT status FROM runs WHERE project_id = %s", (pid,))[0]["status"] == "failed"   # released, not left holding the lease


def test_live_wiring_end_to_end_with_mock_http_and_mock_transport(ctl, dsn):
    plan = Plan(**(PLAN | {"approved_sources": ["openalex", "arxiv"], "target_papers": 5, "daily_cap": 5, "budget_microusd": 500_000, "max_concurrency": 1}))
    pid = ctl.create_project(OWNER, "pilot", plan)
    ctl.approve_plan(OWNER, pid, 1, approve=True)
    http, tr = MockHttp(), MockTransport(1000, 200)
    pipe = build_live_pipeline(ctl, ENV, http=http, transport=tr)
    res = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    assert res.final_status == "committed", res
    assert {u.split("/")[2] for u, _ in http.calls} == {"api.openalex.org", "export.arxiv.org"}
    assert {r["title"]: r["status"] for r in q(dsn, "SELECT title, status FROM papers WHERE project_id = %s", (pid,))} == {
        "Alpha": "analyzed", "Beta without abstract": "needs_review", "Gamma title": "analyzed"}
    assert len(tr.calls) == 5 and {m for m, _ in tr.calls} == {"mock-model"}   # 2 analysis + 2 verification + 1 synthesis
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"]) == (0, 5 * 4000)    # (1000*2 + 200*10) micro-USD per call, from the price table
    assert q(dsn, "SELECT DISTINCT input_tokens, output_tokens FROM usage_events WHERE project_id = %s AND state = 'settled'", (pid,)) == [{"input_tokens": 1000, "output_tokens": 200}]
    rep = ctl.latest_report(OWNER, pid)
    assert rep["status"] == "partial" and n(dsn, "report_citations", pid) == 2
    assert "70% to 80%" in rep["content"]["markdown"] and "12%" in rep["content"]["markdown"]
