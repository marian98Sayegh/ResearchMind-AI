from uuid import uuid4
import pytest
from pydantic import ValidationError
from backend.researchmind.contracts import Citation
from backend.researchmind.llm_dto import (AnalysisOut, VerificationOut, SynthesisOut, resolve_analysis,
                                          resolve_verification, resolve_synthesis)

PAPER, E_UUID = uuid4(), uuid4()
CLAIM_OUT = {"statement": "Accuracy rose by 10 points", "claim_kind": "author_report", "claim_type": "empirical_finding", "evidence": ["E1"], "quote": "70% to 80%",
             "context": {"task": "classification"}, "limitations": [], "uncertainty": "low"}


def analysis(**kw):
    return AnalysisOut.model_validate({"depth": "L2", "summary": "s", "claims": [CLAIM_OUT | kw]})


def test_handles_resolve_to_stored_ids_and_claim_ids_are_stable():
    a = resolve_analysis(analysis(), paper_id=PAPER, evidence_handles={"E1": E_UUID})
    b = resolve_analysis(analysis(), paper_id=PAPER, evidence_handles={"E1": E_UUID})
    assert a.claims[0].evidence_ids == [E_UUID] and a.claims[0].claim_id == b.claims[0].claim_id


def test_unknown_handle_is_rejected():
    with pytest.raises(ValueError, match="unknown evidence handle E9"):
        resolve_analysis(analysis(evidence=["E9"]), paper_id=PAPER, evidence_handles={"E1": E_UUID})


@pytest.mark.parametrize("extra", [{"claim_id": str(uuid4())}, {"cost_usd": 0.01}, {"content_hash": "a" * 64}])
def test_model_cannot_supply_ids_cost_or_hashes(extra):
    with pytest.raises(ValidationError):
        analysis(**extra)


def test_bad_handle_shape_rejected():
    with pytest.raises(ValidationError):
        analysis(evidence=[str(E_UUID)])


def test_verification_resolution():
    c = uuid4()
    out = VerificationOut.model_validate({"items": [{"claim": "C1", "verdict": "PASS", "evidence": ["E1"], "rationale": "r"}]})
    p = resolve_verification(out, claim_handles={"C1": c}, evidence_handles={"E1": E_UUID})
    assert p.verifications[0].claim_id == c
    with pytest.raises(ValueError, match="unknown claim handle"):
        resolve_verification(out, claim_handles={}, evidence_handles={"E1": E_UUID})


def test_synthesis_can_only_cite_verified_claims():
    cite = Citation(claim_id=uuid4(), verification_id=uuid4(), evidence_id=E_UUID)
    ok = SynthesisOut.model_validate({"statements": [{"kind": "finding", "text": "A holds.", "claims": ["C1"]}]})
    assert resolve_synthesis(ok, status="draft", citation_index={"C1": [cite]}).citations == [cite]
    with pytest.raises(ValueError, match="not verified"):
        resolve_synthesis(ok, status="draft", citation_index={})
    uncited = SynthesisOut.model_validate({"statements": [{"kind": "finding", "text": "Drug X cures Y."}]})
    with pytest.raises(ValidationError):
        resolve_synthesis(uncited, status="draft", citation_index={})
