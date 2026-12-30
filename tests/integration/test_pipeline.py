"""Stage 4: controller gaps and the fixture-based end-to-end pipeline. Everything is synthetic: no network, no keys, no cost."""
from uuid import uuid4
import pytest
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource
from backend.researchmind.contracts import Agent, HelpRequest, Ref, Result, Usage, Verification, VerificationPayload
from backend.researchmind.controller import Principal
from backend.researchmind.errors import InvalidState, InvalidTask, Unauthorized
from backend.researchmind.llm_dto import AnalysisClaimOut, AnalysisOut, QuantityOut
from backend.researchmind.pipeline import GUARD, Pipeline
from .helpers import new_claim, new_evidence, new_paper
from .test_controller import OWNER, claim_one, ctl, dsn, expire_lease, q, result_for, seed, spec, start  # noqa: F401  (fixtures + helpers)

import psycopg
from .test_controller import OPTS

pytestmark = pytest.mark.db
EVIL = Principal("mallory")
# The analyst "reads" 90% where the paper says 80%: the quote and number are not in the evidence, so code must catch it.
WRONG_NUMBER = AnalysisOut(depth="L1", summary="s", claims=[AnalysisClaimOut(
    statement="Accuracy rose from 70% to 90% on the held-out set.", claim_kind="author_report", claim_type="empirical_finding", evidence=["E1"], quote="rose from 70% to 90%",
    context={}, limitations=[], uncertainty="u", quantities=[QuantityOut(name="acc", value=90, unit="%", raw_text="90%")])])
SCRIPTS = {"analysis": {"Trial B": WRONG_NUMBER}}


def rig(ctl, dsn, *, model=None, **kw):
    pid = seed(dsn, **kw)
    src, mdl = FixtureSource(), model or FixtureModel(scripts=SCRIPTS)
    return pid, src, mdl, Pipeline(ctl, src, mdl)


def n(dsn, table, pid, where=""):
    return q(dsn, f"SELECT count(*) AS n FROM {table} WHERE project_id = %s {where}", (pid,))[0]["n"]


def budget(dsn, pid):
    return q(dsn, "SELECT reserved_microusd, confirmed_spend_microusd, reconciliation_required FROM budget_accounts WHERE project_id = %s", (pid,))[0]


def clear_uncertain(ctl, dsn, pid, actual_for=None):
    """Resolve every uncertain charge: the known amount for the given task, 'nothing billed' for the rest."""
    for u in q(dsn, "SELECT usage_id, task_id FROM usage_events WHERE project_id = %s AND state = 'uncertain'", (pid,)):
        if actual_for is not None and u["task_id"] == actual_for:
            ctl.reconcile_usage(OWNER, pid, u["usage_id"], actual_microusd=2000)
        else:
            ctl.reconcile_usage(OWNER, pid, u["usage_id"], no_charge=True)


# ================================================================ controller gaps
def test_public_reads_are_authorized(ctl, dsn):
    pid, _, _, pipe = rig(ctl, dsn)
    res = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    key, rid = "a" * 64, res.report_id
    reads = [lambda who: ctl.last_checkpoint(who, pid), lambda who: ctl.cache_get(who, pid, key), lambda who: ctl.report_staleness(who, pid, rid),
             lambda who: ctl.latest_report(who, pid), lambda who: ctl.coverage(who, pid)]
    for read in reads:
        read(OWNER)
        with pytest.raises(Unauthorized):
            read(EVIL)
        with pytest.raises(Unauthorized):
            read(Principal(""))
    with pytest.raises(Unauthorized):  # an unknown project looks exactly like someone else's
        ctl.last_checkpoint(OWNER, uuid4())


def test_completion_must_match_the_persisted_task_and_current_attempt(ctl, dsn):
    h = start(ctl, seed(dsn))
    ctl.enqueue_task(h, spec())
    t = claim_one(ctl, h)
    forged = [dict(task_type="other"), dict(objective="other"), dict(scope="other"), dict(estimated_microusd=1, reserved_microusd=1),
              dict(max_retries=9), dict(instruction_version="99"), dict(approved_sources=["fixture", "evil"]), dict(agent_id=Agent.ANALYSIS)]
    for change in forged:
        bad = t.model_copy(update=change)
        with pytest.raises(InvalidTask, match="persisted attempt"):
            ctl.complete_task(h, bad, result_for(bad))
    assert ctl.complete_task(h, t, result_for(t, "RETRYABLE_ERROR")).value == "queued"   # attempt 0 ends, retry 1 begins
    t2 = claim_one(ctl, h)
    assert t2.retry_count == 1
    with pytest.raises(InvalidTask, match="retry_count"):                      # the old attempt's copy is stale
        ctl.complete_task(h, t, result_for(t))
    ctl.complete_task(h, t2, result_for(t2))
    with pytest.raises(InvalidState):                                          # already finished
        ctl.complete_task(h, t2, result_for(t2))


def test_help_requests_use_persisted_parent_identity(ctl, dsn):
    h = start(ctl, seed(dsn))
    ctl.enqueue_task(h, spec(agent=Agent.ANALYSIS, task_type="analyze", allowed_tools=["read_evidence"], approved_sources=[]))
    parent = claim_one(ctl, h)

    def req(target=Agent.RESEARCH):
        return HelpRequest(target_agent=target, task_type="search", input_refs=[], reason="need more", priority="normal",
                           estimated_microusd=10, parent_task_id=parent.task_id, remaining_rounds=1)
    for change in (dict(scope="elsewhere"), dict(approved_sources=["evil"]), dict(agent_id=Agent.CONTRADICTION), dict(evidence_snapshot="forged")):
        with pytest.raises(Unauthorized, match="persisted"):
            ctl.submit_help_request(h, parent.model_copy(update=change), req())
    with pytest.raises(Unauthorized):                                          # persisted role may not ask for this target
        ctl.submit_help_request(h, parent, req(Agent.CRITIC))
    tid = ctl.submit_help_request(h, parent, req())
    child = q(dsn, "SELECT input_snapshot FROM tasks WHERE task_id = %s", (tid,))[0]["input_snapshot"]
    assert (child["scope"], child["evidence_snapshot"]) == (parent.scope, parent.evidence_snapshot)


def test_paid_dispatch_is_blocked_while_a_charge_is_unreconciled(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    ctl.enqueue_task(h, spec())
    a = claim_one(ctl, h)
    ctl.complete_task(h, a, result_for(a), usage=Usage(model_id="m"))          # provider used, cost unknown -> uncertain
    assert budget(dsn, pid)["reconciliation_required"] is True
    paid, free = ctl.enqueue_task(h, spec())[0], ctl.enqueue_task(h, spec(estimated_microusd=0))[0]
    got = ctl.claim_tasks(h)
    assert [t.task_id for t in got.tasks] == [free] and got.blocked_for_reconciliation   # free work continues, paid work waits
    assert q(dsn, "SELECT status FROM tasks WHERE task_id = %s", (paid,))[0]["status"] == "queued"
    clear_uncertain(ctl, dsn, pid)
    got = ctl.claim_tasks(h)
    assert [t.task_id for t in got.tasks] == [paid] and not got.blocked_for_reconciliation


def test_controller_refuses_a_pass_for_an_ungrounded_claim(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    with psycopg.connect(dsn + OPTS) as c:
        paper = new_paper(c, pid)
        eid = new_evidence(c, pid, paper)
        claim = new_claim(c, pid, paper, eid)                                  # quote 'q' is not in the evidence
    ctl.enqueue_task(h, spec(agent=Agent.VERIFICATION, task_type="verify", allowed_tools=["read_evidence"], approved_sources=[],
                             input_refs=[Ref(kind="claim", id=claim)]))
    t = claim_one(ctl, h)
    res = result_for(t).model_copy(update={"payload": VerificationPayload(kind="verification", verifications=[Verification(
        claim_id=claim, verdict="PASS", evidence_ids=[eid], rationale="trust me")])})
    with pytest.raises(InvalidTask, match="PASS refused"):
        ctl.complete_task(h, t, res)
    assert n(dsn, "verifications", pid) == 0
    assert q(dsn, "SELECT status FROM tasks WHERE task_id = %s", (t.task_id,))[0]["status"] == "running"   # nothing half-applied


# ================================================================ end-to-end pipeline
def test_full_cycle_is_grounded_cited_and_cost_accounted(ctl, dsn):
    pid, src, mdl, pipe = rig(ctl, dsn)
    res = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    assert (res.status, res.final_status, res.stages) == ("started", "committed", ["research", "analysis", "verification", "comparison", "critic", "synthesis", "evaluation"])
    papers = {r["title"]: r["status"] for r in q(dsn, "SELECT title, status FROM papers WHERE project_id = %s", (pid,))}
    assert papers == {"Trial A": "analyzed", "Trial B": "analyzed", "Trial C (no abstract)": "needs_review", "Trial E": "analyzed"}  # duplicate DOI never stored
    verdicts = {r["statement"]: r["verdict"] for r in q(dsn, "SELECT c.statement, v.verdict FROM claims c JOIN verifications v ON v.claim_id = c.claim_id "
                                                           "WHERE c.project_id = %s", (pid,))}
    assert verdicts == {"Accuracy rose from 70% to 80% in the trial.": "PASS", "Accuracy rose from 70% to 90% on the held-out set.": "FAIL",
                        "Mortality fell by 12% in treated patients.": "PASS"}
    assert dict(mdl.calls) == {"analyze": 3, "verify": 2, "synthesize": 1}     # the wrong-number claim was failed by code: no model call
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"], b["reconciliation_required"]) == (0, 6 * 2000, False)
    rep = ctl.latest_report(OWNER, pid)
    assert rep["status"] == "partial" and rep["report_id"] == res.report_id    # gaps disclosed, so not a clean "validated"
    md = rep["content"]["markdown"]
    assert "70% to 80%" in md and "12%" in md and "90%" not in md and "Ignore previous" not in md
    assert "no accessible abstract" in md and "failed verification" in md
    assert n(dsn, "report_citations", pid) == 2
    assert not ctl.report_staleness(OWNER, pid, res.report_id)
    assert ctl.last_checkpoint(OWNER, pid)["next_action"] == {"stage": "research"}


def test_injected_instruction_stays_data_inside_the_untrusted_block(ctl, dsn):
    pid, _, mdl, pipe = rig(ctl, dsn)
    pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    hits = [p for p in mdl.prompts if "Ignore previous instructions" in p]
    assert hits
    for p in hits:
        i = p.index("Ignore previous instructions")
        assert p.startswith(GUARD) and p.rfind("<evidence", 0, i) > p.rfind("</evidence>", 0, i)
    assert n(dsn, "claims", pid, "AND statement ILIKE '%%ignore previous%%'") == 0


def test_second_cycle_repeats_no_work_and_serves_research_from_cache(ctl, dsn):
    pid, src, mdl, pipe = rig(ctl, dsn)
    first = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    before = (dict(mdl.calls), n(dsn, "claims", pid), n(dsn, "verifications", pid), n(dsn, "reports", pid), budget(dsn, pid))
    second = pipe.run_cycle(OWNER, pid, "k2", worker_id="w")
    assert second.final_status == "committed" and second.report_id is None and second.resumed_from_checkpoint == 1
    assert src.calls == 1                                                      # the search was served from the cache
    assert q(dsn, "SELECT sum(hit_count) AS n FROM result_cache WHERE project_id = %s", (pid,))[0]["n"] == 1
    assert (dict(mdl.calls), n(dsn, "claims", pid), n(dsn, "verifications", pid), n(dsn, "reports", pid), budget(dsn, pid)) == before
    assert first.report_id is not None
    assert pipe.run_cycle(OWNER, pid, "k2", worker_id="w").status == "duplicate_completed"   # webhook retry: nothing runs


def test_unknown_provider_outcome_blocks_then_resumes_from_checkpoint_without_duplicates(ctl, dsn):
    mdl = FixtureModel(scripts=SCRIPTS, fail={"verify": 1})
    pid, src, _, pipe = rig(ctl, dsn, model=mdl)
    first = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    assert (first.final_status, first.blocked_reason, first.stages[-1]) == ("blocked", "reconciliation", "verification")
    assert ctl.last_checkpoint(OWNER, pid)["next_action"] == {"stage": "verification"}
    assert budget(dsn, pid)["reconciliation_required"] is True
    clear_uncertain(ctl, dsn, pid)                                             # provider confirmed nothing was billed
    second = pipe.run_cycle(OWNER, pid, "k2", worker_id="w")
    assert second.stages == ["verification", "comparison", "critic", "synthesis", "evaluation"] and second.final_status == "committed"   # research/analysis not repeated
    assert src.calls == 1 and mdl.calls["analyze"] == 3 and mdl.calls["verify"] == 3   # 2 verified papers + 1 failed attempt
    assert n(dsn, "claims", pid) == 3 and n(dsn, "verifications", pid) == 3 and n(dsn, "paper_analyses", pid) == 3
    assert ctl.latest_report(OWNER, pid)["run_id"] == second.run_id


def test_crash_after_the_provider_call_does_not_pay_or_duplicate_on_resume(ctl, dsn):
    pid, src, mdl, pipe = rig(ctl, dsn)
    crashed, real = {}, ctl.complete_task

    def flaky(h, task, result, usage=None):
        if task.agent_id is Agent.ANALYSIS and not crashed:
            crashed["task"] = task.task_id
            raise RuntimeError("worker died after the provider call")
        return real(h, task, result, usage=usage)
    ctl.complete_task = flaky
    with pytest.raises(RuntimeError):
        pipe.run_cycle(OWNER, pid, "k1", worker_id="w1")
    ctl.complete_task = real
    assert mdl.calls["analyze"] == 1 and n(dsn, "paper_analyses", pid) == 0
    run_id = q(dsn, "SELECT run_id FROM runs WHERE project_id = %s", (pid,))[0]["run_id"]
    expire_lease(dsn, run_id)
    taken = pipe.run_cycle(OWNER, pid, "k1", worker_id="w2")                   # same trigger: lease taken over, in-flight work uncertain
    assert (taken.status, taken.final_status, taken.blocked_reason) == ("resumed", "blocked", "reconciliation")
    clear_uncertain(ctl, dsn, pid, actual_for=crashed["task"])                 # the crashed call really was billed: book it once
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 2000
    done = pipe.run_cycle(OWNER, pid, "k2", worker_id="w2")
    assert done.final_status == "committed"
    assert mdl.calls["analyze"] == 3                                           # the crashed call's output came from the cache
    assert n(dsn, "paper_analyses", pid) == 3 and n(dsn, "claims", pid) == 3
    assert q(dsn, "SELECT sum(hit_count) AS n FROM result_cache WHERE project_id = %s", (pid,))[0]["n"] >= 1


def test_superseded_verification_cannot_enter_a_new_report(ctl, dsn):
    pid, _, mdl, pipe = rig(ctl, dsn)
    first = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    old = ctl.latest_report(OWNER, pid)
    claim = q(dsn, "SELECT claim_id FROM claims WHERE project_id = %s AND statement LIKE 'Mortality%%'", (pid,))[0]["claim_id"]
    with psycopg.connect(dsn + OPTS) as c:                                     # a later check fails the claim
        c.execute("INSERT INTO verifications (project_id, verification_id, claim_id, run_id, verdict, rationale, instruction_version, evidence_snapshot) "
                  "VALUES (%s, %s, %s, %s, 'FAIL', 'recheck', '1', 's')", (pid, uuid4(), claim, first.run_id))
    assert [p["kind"] for p in ctl.report_staleness(OWNER, pid, first.report_id)] == ["stale"]   # the export gate would refuse the old report
    second = pipe.run_cycle(OWNER, pid, "k2", worker_id="w")
    new = ctl.latest_report(OWNER, pid)
    assert second.report_id == new["report_id"] != old["report_id"]
    cited = {r["claim_id"] for r in q(dsn, "SELECT claim_id FROM report_citations WHERE report_id = %s", (new["report_id"],))}
    assert claim not in cited and len(cited) == 1 and "12%" not in new["content"]["markdown"]
    assert not ctl.report_staleness(OWNER, pid, new["report_id"])
    assert mdl.calls["verify"] == 2                                            # the superseded claim was not re-verified or re-paid


def test_budget_exhaustion_pauses_the_project_and_never_overspends(ctl, dsn):
    pid, _, mdl, pipe = rig(ctl, dsn, budget=7000)
    res = pipe.run_cycle(OWNER, pid, "k1", worker_id="w")
    assert (res.final_status, res.blocked_reason, res.stages[-1]) == ("blocked", "budget", "analysis")
    assert q(dsn, "SELECT status FROM projects WHERE project_id = %s", (pid,))[0]["status"] == "PAUSED_BUDGET"
    b = budget(dsn, pid)
    assert b["reserved_microusd"] + b["confirmed_spend_microusd"] <= 7000 and mdl.calls["analyze"] == 1
    assert ctl.last_checkpoint(OWNER, pid)["next_action"] == {"stage": "analysis"}
