"""Every contract field must map to a real database column (or an explicit jsonb/derived location), and a new
contract field fails this test until it is mapped (A6)."""
import pytest
from backend.researchmind import contracts as c

pytestmark = pytest.mark.db

JSON_OUT = "tasks.output"
MAP = {
    c.Plan: {f: f"plan_versions.{f}" for f in (
        "question scope approved_sources allow_preprints target_papers daily_cap max_search_attempts max_debate_rounds "
        "budget_microusd timezone report_language schedule_time stopping_criteria date_from date_to max_task_retries "
        "max_concurrency model_policy").split()},
    c.Evidence: {f: f"evidence.{f}" for f in "evidence_id paper_id access_level source_url locator content retrieved_at content_hash".split()},
    c.Candidate: {"paper_id": "papers.paper_id", "title": "papers.title", "source": "source_attempts.source",
                  "source_record_id": "paper_sources.source_record_id", "doi": "paper_identifiers.normalized_identifier",
                  "authors": "papers.authors", "publication_year": "papers.publication_year", "publication_type": "papers.publication_type",
                  "canonical_url": "papers.canonical_url", "access_level": "evidence.access_level", "evidence": "evidence.evidence_id",
                  "relevance_reason": "papers.relevance_reason"},
    c.Quantity: {f: "claims.quantities" for f in "name value unit denominator raw_text".split()},
    c.Claim: {"claim_id": "claims.claim_id", "paper_id": "claims.paper_id", "statement": "claims.statement", "claim_kind": "claims.claim_kind", "claim_type": "claims.claim_type",
              "evidence_ids": "claim_evidence.evidence_id", "context": "claims.context", "limitations": "claims.limitations",
              "uncertainty": "claims.uncertainty", "quote": "claims.quote", "quantities": "claims.quantities", "derivation": "claims.derivation"},
    c.Verification: {"claim_id": "verifications.claim_id", "verdict": "verifications.verdict", "evidence_ids": "verification_evidence.evidence_id",
                     "rationale": "verifications.rationale"},
    c.Relation: {f: f"claim_relations.{f}" for f in "left_claim_id right_claim_id relation_type rationale context_comparison".split()},
    c.Critique: {"claim_id": "critiques.claim_id", "issue_type": "critiques.issue_type", "severity": "critiques.severity", "origin": "critiques.origin",
                 "rationale": "critiques.rationale", "evidence_ids": "critique_evidence.evidence_id", "uncertainty": "critiques.uncertainty"},
    c.Citation: {f: f"report_citations.{f}" for f in "claim_id verification_id evidence_id".split()},
    c.Statement: {f: "reports.content" for f in "kind text citations basis".split()},
    c.Metric: {f: "evaluation_results.metrics" for f in "name value sample_size unit limitation".split()},
    # role payloads ('kind' is the discriminator and is not stored)
    c.OrchestratorPayload: {"action": JSON_OUT, "reason": JSON_OUT, "proposal": "plan_versions.question"},
    c.ResearchPayload: {"candidates": "papers.paper_id", "attempts": "source_attempts.result_count", "warnings": JSON_OUT},
    c.AnalysisPayload: {"paper_id": "paper_analyses.paper_id", "depth": "paper_analyses.depth", "summary": "paper_analyses.summary", "claims": "claims.claim_id"},
    c.VerificationPayload: {"verifications": "verifications.verification_id"},
    c.RedundancyPayload: {"relations": "claim_relations.relation_id", "synthesis_recommendation": JSON_OUT},
    c.ContradictionPayload: {"relations": "claim_relations.relation_id", "dispute_requires_review": JSON_OUT},
    c.CriticPayload: {"critiques": "critiques.critique_id"},
    c.SynthesisPayload: {"statements": "reports.content", "status": "reports.status"},
    c.EvaluationPayload: {"mode": "evaluation_results.mode", "metrics": "evaluation_results.metrics", "limitations": "evaluation_results.limitations"},
    c.OptimizationPayload: {f: f"optimization_proposals.{f}" for f in "hypothesis experiment acceptance_criteria rollback_plan status".split()},
}


@pytest.mark.parametrize("model", MAP, ids=lambda m: m.__name__)
def test_every_contract_field_has_a_storage_location(conn, model):
    fields = set(model.model_fields) - ({"kind"} if model.__name__.endswith("Payload") else set())
    assert fields == set(MAP[model]), f"{model.__name__}: map out of date"
    for location in set(MAP[model].values()):
        table, column = location.split(".")
        found = conn.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = 'researchmind' "
                             "AND table_name = %s AND column_name = %s", (table, column)).fetchone()
        assert found, f"{location} does not exist"
