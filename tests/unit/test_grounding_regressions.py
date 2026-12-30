"""Regressions from the first local-model benchmark probe: the verifier model passed an unsupported generalization, and the analyst
emitted an invented quantity. Both must now be stopped by code BEFORE any model verdict is trusted. No model, no database."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from backend.researchmind.benchmark import perturb
from backend.researchmind.contracts import Claim, Evidence, check_claim_grounding, content_sha256

TEXT = "Accuracy rose from 70% to 80% in the trial. Minority opinions were retained in 3 of 5 debates."
PAPER = uuid4()
EV = Evidence(evidence_id=uuid4(), paper_id=PAPER, access_level="E1", source_url="https://example.org/a", locator="abstract", content=TEXT,
              retrieved_at=datetime.now(timezone.utc), content_hash=content_sha256(TEXT))


def claim(statement="Accuracy rose from 70% to 80% in the trial.", quote="Accuracy rose from 70% to 80% in the trial.", **kw):
    base = dict(claim_id=uuid4(), paper_id=PAPER, statement=statement, claim_kind="author_report", evidence_ids=[EV.evidence_id], context={},
                limitations=[], uncertainty="u", quote=quote)
    return Claim(**(base | kw))


def problems(**kw):
    return check_claim_grounding(claim(**kw), [EV])


def test_a_supported_claim_has_no_problems():
    assert problems() == []


# ---- unsupported generalizations
@pytest.mark.parametrize("suffix", [", and this generalizes to all other populations and settings.", ", and it always holds.", ", regardless of the setting.",
                                    " across all domains.", ", in every debate."])
def test_a_widened_scope_the_evidence_never_states_is_flagged(suffix):
    ps = problems(statement="Accuracy rose from 70% to 80% in the trial" + suffix)
    assert any("widens the scope" in p for p in ps), ps


def test_the_benchmarks_own_overgeneralization_variant_is_caught_by_code():
    assert perturb("Minority opinions were retained.")[1] == "overgeneralization"
    assert any("widens the scope" in p for p in problems(statement=perturb("Minority opinions were retained.")[0]))


def test_scope_words_the_evidence_itself_uses_are_not_flagged():
    text = "The method generalizes to every benchmark we tried, and 3 of 5 runs improved."
    ev = EV.model_copy(update={"content": text, "content_hash": content_sha256(text)})
    c = claim(statement="The method generalizes to every benchmark.", quote="The method generalizes to every benchmark we tried")
    assert check_claim_grounding(c, [ev]) == []


# ---- invented numbers and quantities
def test_a_number_in_the_claim_that_is_not_in_the_evidence_is_flagged():
    assert any("number 90" in p for p in problems(statement="Accuracy rose from 70% to 90% in the trial."))
    assert any("number 10" in p for p in problems(statement="Accuracy rose by 10 points in the trial."))   # arithmetic must be declared derived


def test_derived_claims_may_state_computed_numbers_with_their_derivation():
    assert problems(statement="Accuracy rose by 10 points.", claim_kind="derived", derivation="80 - 70 = 10") == []


@pytest.mark.parametrize("q,expect", [
    (dict(name="BestTokenF1", value=0.0, unit="N/A", raw_text="Accuracy"), "contains no number"),            # the junk quantity the local model emitted
    (dict(name="acc", value=90, unit="%", raw_text="80%"), "does not match its raw_text"),
    (dict(name="acc", value=0.0, unit="%", raw_text="80%"), "does not match its raw_text")])
def test_invented_quantities_are_flagged(q, expect):
    assert any(expect in p for p in problems(quantities=[q])), problems(quantities=[q])


@pytest.mark.parametrize("value", [80, 0.8])
def test_real_quantities_pass_as_a_percentage_or_a_fraction(value):
    assert problems(quantities=[dict(name="acc", value=value, unit="%", raw_text="80%")]) == []
