import unittest
from uuid import uuid4
from datetime import datetime, timezone
from pydantic import ValidationError
from backend.researchmind.contracts import (
    Plan, Evidence, Candidate, Claim, Verification, Result, Task, Relation, Status, TaskState,
    validate_correlation, content_sha256, check_claim_grounding, task_state_for, deterministic_claim_id,
)

PLAN = dict(question="Q", scope="S", approved_sources=["fixture"], allow_preprints=True, target_papers=10, daily_cap=5,
            max_search_attempts=3, max_debate_rounds=2, budget_microusd=0, timezone="Asia/Jerusalem",
            report_language="en", stopping_criteria=["C"])


class TestContracts(unittest.TestCase):
    def setUp(self):
        self.paper = uuid4()
        self.e_id = uuid4()
        self.claim = uuid4()
        self.now = datetime.now(timezone.utc)
        self.cor = dict(project_id=uuid4(), run_id=uuid4(), task_id=uuid4(), agent_id="verification",
                        plan_version=1, sop_version="2.1", instruction_version="1")
        self.ev = dict(evidence_id=self.e_id, paper_id=self.paper, access_level="E1", source_url="https://example.org/a",
                       locator="abstract", content="Fixture text", retrieved_at=self.now,
                       content_hash=content_sha256("Fixture text"))
        self.paper_data = dict(paper_id=self.paper, title="Synthetic paper", source="fixture", source_record_id="test1",
                               publication_type="unknown", canonical_url="https://example.org/a", access_level="E1",
                               evidence=[self.ev], relevance_reason="Synthetic test only")

    # --- Plan (A1: the original suite only ever tested rejection, hiding that valid plans failed on Windows)
    def test_valid_plan_accepted(self):
        self.assertEqual(Plan(**PLAN).timezone, "Asia/Jerusalem")
        self.assertEqual(Plan(**(PLAN | {"timezone": "UTC"})).max_concurrency, 2)

    def test_plan_requires_positive_limits(self):
        with self.assertRaises(ValidationError) as cm:
            Plan(**(PLAN | {"target_papers": 0}))
        self.assertEqual(cm.exception.errors()[0]["loc"], ("target_papers",))

    def test_plan_rejects_bad_timezone_and_dates(self):
        for bad in ("Mars/Olympus", "", "../etc/passwd"):
            with self.assertRaises(ValidationError) as cm:
                Plan(**(PLAN | {"timezone": bad}))
            self.assertEqual(cm.exception.errors()[0]["loc"], ("timezone",), bad)
        with self.assertRaises(ValidationError):
            Plan(**(PLAN | {"date_from": "2025-02-01", "date_to": "2025-01-01"}))

    # --- Evidence and candidates
    def test_evidence_valid(self):
        self.assertEqual(Evidence(**self.ev).access_level, "E1")

    def test_evidence_missing_content(self):
        with self.assertRaises(ValidationError):
            Evidence(**(self.ev | {"content": " "}))

    def test_evidence_hash_must_match_content(self):
        with self.assertRaises(ValidationError):
            Evidence(**(self.ev | {"content": "Different text"}))

    def test_metadata_cannot_supply_evidence(self):
        with self.assertRaises(ValidationError):
            Candidate(**(self.paper_data | {"access_level": "E0"}))

    def test_abstract_must_have_text(self):
        with self.assertRaises(ValidationError):
            Candidate(**(self.paper_data | {"evidence": []}))

    def test_no_cross_paper_evidence(self):
        with self.assertRaises(ValidationError):
            Candidate(**(self.paper_data | {"paper_id": uuid4()}))

    # --- Verification, relations
    def test_pass_requires_evidence(self):
        with self.assertRaises(ValidationError):
            Verification(claim_id=self.claim, verdict="PASS", evidence_ids=[], rationale="fixture")

    def test_insufficient_evidence_valid_without_evidence(self):
        v = Verification(claim_id=self.claim, verdict="INSUFFICIENT_EVIDENCE", evidence_ids=[], rationale="missing")
        self.assertEqual(v.verdict.value, "INSUFFICIENT_EVIDENCE")

    def test_invalid_verdict(self):
        with self.assertRaises(ValidationError):
            Verification(claim_id=self.claim, verdict="MAYBE", evidence_ids=[], rationale="fixture")

    def test_self_relation(self):
        with self.assertRaises(ValidationError):
            Relation(left_claim_id=self.claim, right_claim_id=self.claim, relation_type="AGREEMENT", rationale="fixture", context_comparison={})

    def test_relation_is_stored_in_canonical_order(self):
        a, b = sorted([uuid4(), uuid4()])
        for l, r in ((a, b), (b, a)):
            rel = Relation(left_claim_id=l, right_claim_id=r, relation_type="AGREEMENT", rationale="x", context_comparison={})
            self.assertEqual((rel.left_claim_id, rel.right_claim_id), (a, b))

    # --- Result envelope
    def test_role_payload_mismatch(self):
        with self.assertRaises(ValidationError):
            Result(**self.cor, status="SUCCESS", payload={"kind": "research", "candidates": [], "attempts": 0, "warnings": []})

    def test_success_without_payload_is_invalid(self):
        with self.assertRaises(ValidationError):
            Result(**self.cor, status="SUCCESS")

    def test_error_needs_details_and_carries_no_payload(self):
        with self.assertRaises(ValidationError):
            Result(**self.cor, status="FATAL_ERROR")
        with self.assertRaises(ValidationError):
            Result(**self.cor, status="RETRYABLE_ERROR", payload={"kind": "verification", "verifications": []},
                   error={"code": "x", "summary": "y"})

    def test_task_budget_and_retry_validation(self):
        base = dict(objective="Check", task_type="verify", scope="synthetic", approved_sources=[], allowed_tools=[], input_refs=[],
                    checkpoint_version=0, deadline=self.now, estimated_microusd=10, reserved_microusd=10, retry_count=0,
                    max_retries=1, evidence_snapshot="fixture")
        with self.assertRaises(ValidationError):
            Task(**self.cor, **(base | {"reserved_microusd": 5}))
        with self.assertRaises(ValidationError):
            Task(**self.cor, **(base | {"retry_count": 2}))
        t = Task(**self.cor, **base)
        r = Result(**self.cor, status="SUCCESS", payload={"kind": "verification", "verifications": []})
        validate_correlation(t, r)
        other = Result(**(self.cor | {"project_id": uuid4()}), status="SUCCESS", payload={"kind": "verification", "verifications": []})
        with self.assertRaises(ValueError):
            validate_correlation(t, other)

    def test_unknown_fields_forbidden(self):
        with self.assertRaises(ValidationError):
            Evidence(**self.ev, unauthorized="no")

    def test_status_to_task_state_mapping(self):
        self.assertEqual(task_state_for(Status.SUCCESS, 0, 2), TaskState.SUCCEEDED)
        self.assertEqual(task_state_for(Status.INSUFFICIENT_EVIDENCE, 0, 2), TaskState.NEEDS_REVIEW)
        self.assertEqual(task_state_for(Status.NEEDS_REVIEW, 0, 2), TaskState.NEEDS_REVIEW)
        self.assertEqual(task_state_for(Status.RETRYABLE_ERROR, 1, 2), TaskState.QUEUED)
        self.assertEqual(task_state_for(Status.RETRYABLE_ERROR, 2, 2), TaskState.FAILED)  # retries exhausted
        self.assertEqual(task_state_for(Status.FATAL_ERROR, 0, 2), TaskState.FAILED)
        self.assertEqual(task_state_for(Status.SKIPPED, 0, 2), TaskState.SKIPPED)


class TestClaimGrounding(unittest.TestCase):
    def setUp(self):
        self.paper = uuid4()
        text = "Accuracy rose from 70% to 80%  on the\nbenchmark."
        self.ev = Evidence(evidence_id=uuid4(), paper_id=self.paper, access_level="E1", source_url="https://example.org/a",
                           locator="abstract", content=text, retrieved_at=datetime.now(timezone.utc), content_hash=content_sha256(text))

    def claim(self, **kw):
        base = dict(claim_id=uuid4(), paper_id=self.paper, statement="Accuracy rose from 70% to 80%", claim_kind="author_report",
                    evidence_ids=[self.ev.evidence_id], context={}, limitations=[], uncertainty="low",
                    quote="from 70% to 80% on the benchmark")
        return Claim(**(base | kw))

    def test_grounded_claim_has_no_problems_and_whitespace_is_normalised(self):
        self.assertEqual(check_claim_grounding(self.claim(), [self.ev]), [])

    def test_invented_quote_and_number_are_flagged(self):
        self.assertIn("quote not found in cited evidence", check_claim_grounding(self.claim(quote="from 70% to 90%"), [self.ev]))
        q = dict(name="acc", value=90, unit="%", raw_text="90%")
        self.assertTrue(any("raw_text" in p for p in check_claim_grounding(self.claim(quantities=[q]), [self.ev])))

    def test_unknown_or_cross_paper_evidence_is_flagged(self):
        c = self.claim(evidence_ids=[uuid4()])
        self.assertTrue(any("unknown or cross-paper" in p for p in check_claim_grounding(c, [self.ev])))
        other = self.ev.model_copy(update={"paper_id": uuid4()})
        self.assertTrue(check_claim_grounding(self.claim(), [other]))

    def test_derived_claim_needs_derivation(self):
        with self.assertRaises(ValidationError):
            self.claim(claim_kind="derived")
        self.assertEqual(self.claim(claim_kind="derived", derivation="80-70=10 percentage points").claim_kind, "derived")

    def test_claim_id_is_deterministic(self):
        e = [self.ev.evidence_id]
        self.assertEqual(deterministic_claim_id(self.paper, "A  b", e), deterministic_claim_id(self.paper, "A b", e))
        self.assertNotEqual(deterministic_claim_id(self.paper, "A b", e), deterministic_claim_id(self.paper, "A c", e))


if __name__ == "__main__":
    unittest.main()
