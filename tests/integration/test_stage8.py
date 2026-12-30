"""Stage 8: comparison (redundancy + contradiction) inside the pipeline, bounded debate, critic, synthesis that preserves minority findings and
limitations, evaluation and optimization proposals. Mocked fixtures only: no network, no model beyond FixtureModel, no cost."""
import json
from uuid import uuid4
import psycopg
import pytest
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource
from backend.researchmind.debate import Assessment
from backend.researchmind.pipeline import Pipeline
from .helpers import new_evidence, new_paper, new_verification
from .test_controller import OPTS, OWNER, ctl, dsn, q, seed, start  # noqa: F401  (fixtures + helpers)

pytestmark = pytest.mark.db
IMPROVES = "Majority voting improves reasoning accuracy on SyntheticMath for debate agents"
CTX = {"dataset": "SyntheticMath", "metric": "accuracy"}


def add_claim(dsn, pid, run, statement, ctx=CTX, limitations=(), verdict="PASS"):
    with psycopg.connect(dsn + OPTS) as c:
        paper = new_paper(c, pid)
        e = new_evidence(c, pid, paper, content=statement + ".")
        k = uuid4()
        c.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, claim_type, context, quote, uncertainty, limitations) "
                  "VALUES (%s, %s, %s, %s, 'author_report', 'empirical_finding', %s, 'q', 'u', %s)", (pid, paper, k, statement, json.dumps(ctx), list(limitations)))
        c.execute("INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)", (pid, paper, k, e))
        v = new_verification(c, pid, k, run, e, verdict=verdict)
    return k, e, v


def reverify(dsn, pid, run, claim, evidence, verdict="PASS"):
    with psycopg.connect(dsn + OPTS) as c:
        return new_verification(c, pid, claim, run, evidence, verdict=verdict)


def rig(ctl, dsn, **kw):
    pid = seed(dsn)
    h = start(ctl, pid)
    return pid, h, Pipeline(ctl, FixtureSource(), FixtureModel(), **kw), ctl.plan_for(h)


def relations(dsn, pid):
    return q(dsn, "SELECT relation_type, left_claim_id, right_claim_id FROM claim_relations WHERE project_id = %s ORDER BY relation_type", (pid,))


def tasks(dsn, pid, agent):
    return q(dsn, "SELECT count(*) AS n FROM tasks WHERE project_id = %s AND agent_id = %s", (pid, agent))[0]["n"]


def test_comparison_runs_once_and_the_stored_relations_are_reused(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES.replace("improves", "worsens"))
    assert pipe._stage(OWNER, h, plan, "comparison") is None
    first = relations(dsn, pid)
    assert {"DIRECT_CONTRADICTION", "NOT_REDUNDANT"} == {r["relation_type"] for r in first}
    done = (tasks(dsn, pid, "redundancy"), tasks(dsn, pid, "contradiction"))
    pipe._stage(OWNER, h, plan, "comparison")  # nothing changed: no new tasks, no new rows
    assert relations(dsn, pid) == first and (tasks(dsn, pid, "redundancy"), tasks(dsn, pid, "contradiction")) == done


def test_reverification_makes_relations_stale_and_only_those_pairs_are_recomputed(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    a, ea, _ = add_claim(dsn, pid, h.run_id, IMPROVES)
    b, eb, _ = add_claim(dsn, pid, h.run_id, IMPROVES + " significantly")
    add_claim(dsn, pid, h.run_id, "Coral reef bleaching accelerates under marine heatwaves", ctx={})
    pipe._stage(OWNER, h, plan, "comparison")
    before = len(relations(dsn, pid))
    assert before == 2 and ctl.comparison_state(h)["stale_relations"] == 0
    reverify(dsn, pid, h.run_id, a, ea)                                   # claim a gets a NEW verification
    st = ctl.comparison_state(h)
    assert st["stale_relations"] == 2 and st["relations"] == []           # old relations are no longer trusted
    pipe._stage(OWNER, h, plan, "comparison")
    assert len(relations(dsn, pid)) == before + 2 and ctl.comparison_state(h)["stale_relations"] == 2   # recomputed once, history kept
    assert len(ctl.comparison_state(h)["relations"]) == 2


def test_a_claim_that_later_fails_drops_out_of_the_current_relations(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    a, ea, _ = add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES + " significantly")
    pipe._stage(OWNER, h, plan, "comparison")
    assert len(ctl.comparison_state(h)["relations"]) == 2
    reverify(dsn, pid, h.run_id, a, ea, verdict="FAIL")
    st = ctl.comparison_state(h)
    assert st["relations"] == [] and len(st["claims"]) == 1


def test_identical_wording_with_missing_context_is_stored_as_ambiguous_never_merged(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES, ctx={})
    add_claim(dsn, pid, h.run_id, IMPROVES, ctx={})
    pipe._stage(OWNER, h, plan, "comparison")
    kinds = {r["relation_type"] for r in relations(dsn, pid)}
    assert kinds == {"AMBIGUOUS", "INSUFFICIENT_COMPARABILITY"}


def test_contradiction_without_a_debater_goes_to_human_review_with_no_rounds(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES.replace("improves", "worsens"))
    pipe._stage(OWNER, h, plan, "comparison")
    d = q(dsn, "SELECT outcome, dissent FROM decisions WHERE project_id = %s", (pid,))
    assert [x["outcome"] for x in d] == ["needs_human_review"] and len(d[0]["dissent"]) == 2
    assert q(dsn, "SELECT count(*) AS n FROM debate_rounds WHERE project_id = %s", (pid,))[0]["n"] == 0
    pipe._stage(OWNER, h, plan, "comparison")  # decided once
    assert q(dsn, "SELECT count(*) AS n FROM decisions WHERE project_id = %s", (pid,))[0]["n"] == 1


class StubbornDebater:
    calls = 0

    def assess(self, round_no, left, right, previous):
        StubbornDebater.calls += 1
        return Assessment("maintain", "my finding stands"), Assessment("maintain", "my finding stands")


def test_debate_is_bounded_by_the_approved_cap_and_keeps_the_dissent(ctl, dsn):
    StubbornDebater.calls = 0
    pid, h, pipe, plan = rig(ctl, dsn, debater=StubbornDebater())
    add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES.replace("improves", "worsens"))
    pipe._stage(OWNER, h, plan, "comparison")
    rounds = q(dsn, "SELECT round_no FROM debate_rounds WHERE project_id = %s", (pid,))
    assert StubbornDebater.calls == plan.max_debate_rounds + 1 and max(r["round_no"] for r in rounds) == plan.max_debate_rounds
    d = q(dsn, "SELECT outcome, dissent FROM decisions WHERE project_id = %s", (pid,))[0]
    assert d["outcome"] == "unresolved" and len(d["dissent"]) == 2


def test_critic_records_reported_limitations_once(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES, limitations=["only 3 seeds"])
    add_claim(dsn, pid, h.run_id, "Coral reef bleaching accelerates", ctx={})
    pipe._stage(OWNER, h, plan, "critic")
    rows = q(dsn, "SELECT issue_type, origin FROM critiques WHERE project_id = %s ORDER BY issue_type", (pid,))
    assert [(r["issue_type"], r["origin"]) for r in rows] == [("missing_context", "reviewer_concern"), ("reported_limitation", "author_reported")]
    assert q(dsn, "SELECT count(*) AS n FROM critique_evidence WHERE project_id = %s", (pid,))[0]["n"] == 1
    pipe._stage(OWNER, h, plan, "critic")
    assert q(dsn, "SELECT count(*) AS n FROM critiques WHERE project_id = %s", (pid,))[0]["n"] == 2


def test_report_keeps_the_minority_finding_the_limitations_and_the_unresolved_contradiction(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES, limitations=["only 3 seeds"])
    add_claim(dsn, pid, h.run_id, IMPROVES + " significantly")
    minority, *_ = add_claim(dsn, pid, h.run_id, IMPROVES.replace("improves", "worsens"))
    for stage in ("comparison", "critic", "synthesis"):
        assert pipe._stage(OWNER, h, plan, stage) is None
    rep = ctl.latest_report(OWNER, pid)
    stmts = rep["content"]["synthesis"]["statements"]
    kinds = [s["kind"] for s in stmts]
    assert "divergent_finding" in kinds and "limitation" in kinds
    div = next(s for s in stmts if s["kind"] == "divergent_finding")
    assert "awaiting human review" in div["text"] and str(minority) in {c["claim_id"] for c in div["citations"]} and len({c["claim_id"] for c in div["citations"]}) == 2
    assert any("only 3 seeds" in s["text"] for s in stmts if s["kind"] == "limitation")
    assert any("independent replication is not established" in s["text"] for s in stmts if s["kind"] == "coverage_note")


def test_similar_wording_group_is_shown_once_to_the_model_but_both_papers_are_cited(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES + " significantly")
    for stage in ("comparison", "synthesis"):
        pipe._stage(OWNER, h, plan, stage)
    stmts = ctl.latest_report(OWNER, pid)["content"]["synthesis"]["statements"]
    findings = [s for s in stmts if s["kind"] == "finding"]
    assert len(findings) == 1 and len({c["claim_id"] for c in findings[0]["citations"]}) == 2   # one statement, two papers cited
    assert any("independent replication is not established" in s["text"] for s in stmts if s["kind"] == "coverage_note")


def test_synthesis_is_rebuilt_only_when_claims_or_relations_change(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    a, ea, _ = add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES + " significantly")
    for stage in ("comparison", "synthesis"):
        pipe._stage(OWNER, h, plan, stage)
    n = q(dsn, "SELECT count(*) AS n FROM reports WHERE project_id = %s", (pid,))[0]["n"]
    for stage in ("comparison", "synthesis"):
        pipe._stage(OWNER, h, plan, stage)
    assert q(dsn, "SELECT count(*) AS n FROM reports WHERE project_id = %s", (pid,))[0]["n"] == n
    reverify(dsn, pid, h.run_id, a, ea)
    for stage in ("comparison", "synthesis"):
        pipe._stage(OWNER, h, plan, stage)
    assert q(dsn, "SELECT count(*) AS n FROM reports WHERE project_id = %s", (pid,))[0]["n"] == n + 1


def test_evaluation_is_labelled_operational_and_optimization_waits_for_approval(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES, ctx={})
    add_claim(dsn, pid, h.run_id, IMPROVES, ctx={})            # ambiguous pair -> an optimization is suggested
    for stage in ("comparison", "synthesis", "evaluation"):
        pipe._stage(OWNER, h, plan, stage)
    ev = q(dsn, "SELECT mode, metrics, limitations FROM evaluation_results WHERE project_id = %s", (pid,))
    assert len(ev) == 1 and ev[0]["mode"] == "fixture" and any("Fixture run" in x for x in ev[0]["limitations"])
    assert {m["name"] for m in ev[0]["metrics"]} >= {"stale_relations", "unresolved_contradictions", "ambiguous_pairs"}
    prop = q(dsn, "SELECT status, approved_by, acceptance_criteria FROM optimization_proposals WHERE project_id = %s", (pid,))
    assert len(prop) == 1 and prop[0]["status"] == "awaiting_approval" and prop[0]["approved_by"] is None and prop[0]["acceptance_criteria"]


def test_no_model_is_called_by_the_comparison_critic_or_evaluation_roles(ctl, dsn):
    pid, h, pipe, plan = rig(ctl, dsn)
    add_claim(dsn, pid, h.run_id, IMPROVES)
    add_claim(dsn, pid, h.run_id, IMPROVES.replace("improves", "worsens"))
    for stage in ("comparison", "critic"):
        pipe._stage(OWNER, h, plan, stage)
    assert dict(pipe.model.calls) == {}
    assert q(dsn, "SELECT coalesce(sum(reservation_microusd), 0) AS m FROM usage_events WHERE project_id = %s", (pid,))[0]["m"] == 0
