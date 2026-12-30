"""One valid and at least one invalid case for each of the 10 role payloads, plus synthesis rendering."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from pydantic import TypeAdapter, ValidationError
from backend.researchmind.contracts import (Payload, SynthesisPayload, Citation, content_sha256, render_markdown)

ADAPTER = TypeAdapter(Payload)
C1, C2, V1, E1, P1 = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
CITE = {"claim_id": C1, "verification_id": V1, "evidence_id": E1}
PLAN = dict(question="Q", scope="S", approved_sources=["fixture"], allow_preprints=True, target_papers=10, daily_cap=5,
            max_search_attempts=3, max_debate_rounds=2, budget_microusd=0, timezone="UTC", report_language="en", stopping_criteria=["C"])
REL = dict(left_claim_id=C1, right_claim_id=C2, rationale="r", context_comparison={})
CLAIM = dict(claim_id=C1, paper_id=P1, statement="s", claim_kind="author_report", evidence_ids=[E1], context={}, limitations=[],
             uncertainty="u", quote="q")

VALID = {
    "orchestrator": {"kind": "orchestrator", "action": "request_approval", "reason": "r", "proposal": PLAN},
    "research": {"kind": "research", "candidates": [], "attempts": 1, "warnings": []},
    "analysis": {"kind": "analysis", "paper_id": P1, "depth": "L1", "summary": "s", "claims": [CLAIM]},
    "verification": {"kind": "verification", "verifications": [{"claim_id": C1, "verdict": "PASS", "evidence_ids": [E1], "rationale": "r"}]},
    "redundancy": {"kind": "redundancy", "relations": [REL | {"relation_type": "PARAPHRASE"}], "synthesis_recommendation": "merge"},
    "contradiction": {"kind": "contradiction", "relations": [REL | {"relation_type": "DIRECT_CONTRADICTION"}], "dispute_requires_review": True},
    "critic": {"kind": "critic", "critiques": [{"claim_id": C1, "issue_type": "sample", "severity": "low", "origin": "reviewer_concern",
                                                "rationale": "r", "evidence_ids": [], "uncertainty": "u"}]},
    "synthesis": {"kind": "synthesis", "status": "draft", "statements": [{"kind": "finding", "text": "t", "citations": [CITE]}]},
    "evaluation": {"kind": "evaluation", "mode": "live", "limitations": [],
                   "metrics": [{"name": "cost", "value": None, "sample_size": 0, "unit": "usd", "limitation": "no cost log"}]},
    "optimization": {"kind": "optimization", "hypothesis": "h", "experiment": "e", "acceptance_criteria": ["no recall loss"],
                     "rollback_plan": "revert", "status": "draft"},
}

INVALID = {
    "orchestrator": {**VALID["orchestrator"], "proposal": None},                         # approval request without a plan
    "research": {**VALID["research"], "attempts": -1},
    "analysis": {**VALID["analysis"], "claims": [CLAIM | {"paper_id": uuid4()}]},        # cross-paper claim
    "verification": {"kind": "verification", "verifications": [{"claim_id": C1, "verdict": "PASS", "evidence_ids": [], "rationale": "r"}]},
    "redundancy": {**VALID["redundancy"], "relations": [REL | {"relation_type": "DIRECT_CONTRADICTION"}]},
    "contradiction": {**VALID["contradiction"], "relations": [REL | {"relation_type": "PARAPHRASE"}]},
    "critic": {"kind": "critic", "critiques": [{"claim_id": C1, "issue_type": "x", "severity": "low", "origin": "author_reported",
                                                "rationale": "r", "evidence_ids": [], "uncertainty": "u"}]},  # author-reported needs evidence
    "synthesis": {"kind": "synthesis", "status": "draft", "statements": [{"kind": "finding", "text": "Drug X cures Y.", "citations": []}]},
    "evaluation": {**VALID["evaluation"], "metrics": [{"name": "cost", "value": None, "sample_size": 0, "unit": "usd"}]},  # unknown must say why
    "optimization": {**VALID["optimization"], "acceptance_criteria": []},
}


@pytest.mark.parametrize("role", VALID)
def test_valid_payload(role):
    assert ADAPTER.validate_python(VALID[role]).kind == role


@pytest.mark.parametrize("role", INVALID)
def test_invalid_payload(role):
    with pytest.raises(ValidationError):
        ADAPTER.validate_python(INVALID[role])


def test_all_ten_roles_covered():
    assert set(VALID) == set(INVALID) and len(VALID) == 10


def test_fixture_evaluation_must_be_labelled_synthetic():
    with pytest.raises(ValidationError):
        ADAPTER.validate_python({"kind": "evaluation", "mode": "fixture", "metrics": [], "limitations": []})


def test_hypothesis_needs_no_citation_but_is_rendered_separately():
    p = SynthesisPayload(kind="synthesis", status="partial", statements=[
        {"kind": "finding", "text": "A holds.", "citations": [CITE]},
        {"kind": "hypothesis", "text": "B might hold."},
        {"kind": "coverage_note", "text": "Only OpenAlex searched."}])
    md = render_markdown(p)
    assert "## Findings" in md and "[C:" in md
    assert "## Hypotheses (unverified, not findings)" in md and "B might hold." in md
    assert p.citations == [Citation(**CITE)]
