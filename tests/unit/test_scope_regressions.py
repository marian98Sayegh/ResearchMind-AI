"""Regression for the observed local-model false accept ("improves ... for all LLMs and tasks" passed on an abstract that says eight datasets).
Code now flags unsupported universal claims for REVIEW (never a silent PASS, never a proven FAIL), and keeps bounded scopes ("all six datasets") valid.
Original benchmark results are only read, never rewritten. No model, no database."""
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import pytest
from backend.researchmind.contracts import Claim, Evidence, check_claim_grounding, content_sha256, split_problems

ROOT = Path(__file__).resolve().parents[2]
TEXT = ("Experiments on eight benchmark datasets show gains. The method reaches 81.2% precision with positive net gain across all six datasets "
        "and all 20 random seed trials. Each agent keeps its own answer.")
PAPER = uuid4()
EV = Evidence(evidence_id=uuid4(), paper_id=PAPER, access_level="E1", source_url="https://example.org/a", locator="abstract", content=TEXT,
              retrieved_at=datetime.now(timezone.utc), content_hash=content_sha256(TEXT))


def check(statement, quote="Each agent keeps its own answer."):
    c = Claim(claim_id=uuid4(), paper_id=PAPER, statement=statement, claim_kind="author_report", evidence_ids=[EV.evidence_id], context={},
              limitations=[], uncertainty="u", quote=quote)
    return split_problems(check_claim_grounding(c, [EV]))


@pytest.mark.parametrize("statement", [
    "The method improves results for all LLMs and tasks.", "It works for every model.", "It holds in all domains.",
    "It applies to any other setting.", "It helps all other populations.", "It generalizes widely.", "It always improves accuracy."])
def test_unsupported_universal_claims_are_flagged_for_review_not_failed(statement):
    hard, review = check(statement)
    assert review and not hard, (hard, review)


@pytest.mark.parametrize("statement", [
    "Positive net gain across all six datasets.", "Positive net gain across all 20 random seed trials.",
    "Gains on all eight benchmark datasets.", "Each agent keeps its own answer."])
def test_valid_scoped_findings_are_preserved(statement):
    assert check(statement) == ([], [])


def test_a_bounded_scope_with_an_invented_count_is_a_hard_failure():
    hard, review = check("Positive net gain across all 12 datasets.")
    assert hard and not review


needs_benchmark = pytest.mark.skipif(not (ROOT / "benchmark_negative").is_dir(), reason="the private labelled benchmark is not part of the public release")

@needs_benchmark
def test_the_original_negative_benchmark_item_is_now_caught_by_code_and_its_stored_result_is_untouched():
    neg = ROOT / "benchmark_negative"
    item = next(r for r in map(json.loads, (neg / "candidates.jsonl").read_text(encoding="utf-8").splitlines()) if r["item_id"] == "3f5ddfabb700670c")
    ev = Evidence(evidence_id=uuid4(), paper_id=PAPER, access_level="E1", source_url=item["url"], locator="abstract", content=item["evidence"],
                  retrieved_at=datetime.now(timezone.utc), content_hash=content_sha256(item["evidence"]))
    c = Claim(claim_id=uuid4(), paper_id=PAPER, statement=item["claim"], claim_kind="author_report", evidence_ids=[ev.evidence_id], context={},
              limitations=[], uncertainty="u", quote=item["quote"])
    hard, review = split_problems(check_claim_grounding(c, [ev]))
    assert review and not hard
    old = json.loads((neg / "results_qwen2.5_7b.json").read_text(encoding="utf-8"))["3f5ddfabb700670c"]
    assert old["verdict"] == "PASS" and old["by"] == "model"  # the recorded first result stays as it was


@needs_benchmark
def test_benchmark_verdict_for_the_unsupported_universal_item_is_decided_by_code_without_any_model_call():
    from backend.researchmind import benchmark as B
    item = next(i for i in B.load_items(ROOT / "benchmark_negative" / "candidates.jsonl") if i.item_id == "3f5ddfabb700670c")
    out = B.system_verdict(item, provider=None)  # a model call would raise AttributeError on None
    assert out["verdict"] == "NEEDS_REVIEW" and out["by"] == "code" and out["input_tokens"] == 0


def test_pipeline_flags_review_only_problems_as_needs_review_and_real_defects_as_fail():
    from backend.researchmind.contracts import Verdict
    from backend.researchmind.pipeline import Pipeline
    ok = Claim(claim_id=uuid4(), paper_id=PAPER, statement="Each agent keeps its own answer.", claim_kind="author_report", evidence_ids=[EV.evidence_id],
               context={}, limitations=[], uncertainty="u", quote="Each agent keeps its own answer.")
    univ = ok.model_copy(update={"claim_id": uuid4(), "statement": "It works for every model."})
    bad = ok.model_copy(update={"claim_id": uuid4(), "quote": "text that is not in the evidence"})
    fails, grounded = Pipeline._split([ok, univ, bad], [EV])
    assert [c.claim_id for c in grounded] == [ok.claim_id]
    assert {v.claim_id: v.verdict for v in fails} == {univ.claim_id: Verdict.NEEDS_REVIEW, bad.claim_id: Verdict.FAIL}
