"""Stage 8 pure roles: bounded debate, critic, evaluation, optimization. No database, network or model."""
from uuid import uuid4
import pytest
from backend.researchmind.contracts import Claim
from backend.researchmind.debate import Assessment, run_debate
from backend.researchmind.roles.review import critique_claims, evaluate, propose


class Script:
    def __init__(self, *pairs):
        self.pairs, self.calls = list(pairs), 0

    def assess(self, n, left, right, previous):
        self.calls += 1
        return self.pairs[min(n, len(self.pairs) - 1)]


def A(stance):
    return Assessment(stance, "r")


def test_no_debater_means_human_review_with_both_findings_kept():
    out = run_debate(None, "L", "R", 2)
    assert out.outcome == "needs_human_review" and not out.rounds and len(out.dissent) == 2


def test_debate_never_exceeds_the_cap_and_ends_unresolved_with_dissent():
    d = Script((A("maintain"), A("maintain")))
    out = run_debate(d, "L", "R", 2)
    assert d.calls == 3 and {r[0] for r in out.rounds} == {0, 1, 2} and out.outcome == "unresolved" and len(out.dissent) == 2


def test_only_agreement_on_context_resolves():
    assert run_debate(Script((A("concede_context"), A("concede_context"))), "L", "R", 2).outcome == "resolved"
    assert run_debate(Script((A("concede_context"), A("maintain")), (A("concede_context"), A("concede_context"))), "L", "R", 2).outcome == "resolved"


def test_a_concession_that_a_claim_is_wrong_is_not_proof():
    out = run_debate(Script((A("concede_wrong"), A("maintain"))), "L", "R", 2)
    assert out.outcome == "needs_human_review" and len(out.dissent) == 2


def claim(**kw):
    base = dict(claim_id=uuid4(), paper_id=uuid4(), statement="s", claim_kind="author_report", evidence_ids=[uuid4()], context={"dataset": "D"},
                limitations=[], uncertainty="u", quote="q")
    return Claim(**(base | kw))


def test_critic_restates_reported_limitations_and_flags_missing_context_only_once():
    a, b = claim(limitations=["only 3 seeds"]), claim(context={})
    ev = {a.claim_id: a.evidence_ids, b.claim_id: b.evidence_ids}
    out = critique_claims([a, b], ev, set())
    assert {(c.issue_type, c.origin) for c in out} == {("reported_limitation", "author_reported"), ("missing_context", "reviewer_concern")}
    assert next(c for c in out if c.issue_type == "reported_limitation").evidence_ids == a.evidence_ids
    assert critique_claims([a, b], ev, {a.claim_id, b.claim_id}) == []


def test_critic_labels_interpretations():
    c = claim(claim_kind="analyst_interpretation")
    assert [x.issue_type for x in critique_claims([c], {}, set())] == ["interpretation_not_author_stated"]


def counts(**kw):
    return {"claims": 3, "relations_by_type": {}, "stale": 0, "unresolved": 0} | kw


def test_evaluation_is_operational_and_labels_fixtures():
    ev = evaluate(counts(relations_by_type={"AMBIGUOUS": 2}), mode="fixture")
    assert ev.mode == "fixture" and any("Fixture run" in x for x in ev.limitations) and any("no relation accuracy" in x for x in ev.limitations)
    assert {m.name for m in ev.metrics} >= {"ambiguous_pairs", "stale_relations"}
    assert not any("accuracy" in m.name for m in ev.metrics)


def test_optimization_is_only_a_proposal_awaiting_approval_or_nothing():
    amb = propose(evaluate(counts(relations_by_type={"AMBIGUOUS": 1})))
    assert amb.status == "awaiting_approval" and amb.acceptance_criteria and "approves" in amb.rollback_plan
    unres = propose(evaluate(counts(unresolved=1, relations_by_type={"DIRECT_CONTRADICTION": 1})))
    assert unres is not None and "judge" in unres.hypothesis
    assert propose(evaluate(counts())) is None
