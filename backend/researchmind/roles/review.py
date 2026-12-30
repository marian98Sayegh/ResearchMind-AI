"""Stage 8 code-only roles: Critic, Evaluation, Optimization. Deterministic, no network, no model, so they cost nothing and cannot invent evidence.
Critic restates what is already stored (authors' own limitations) and flags missing context; it never adds scientific claims."""
from __future__ import annotations
from typing import Iterable
from uuid import UUID
from ..contracts import Claim, Critique, EvaluationPayload, Metric, OptimizationPayload


def critique_claims(claims: Iterable[Claim], evidence: dict[UUID, list[UUID]], already: set[UUID]) -> list[Critique]:
    """One-time critique per claim (claims are immutable, so the critique never goes stale)."""
    out = []
    for c in claims:
        if c.claim_id in already:
            continue
        ev = list(evidence.get(c.claim_id) or c.evidence_ids)
        for lim in c.limitations:
            out.append(Critique(claim_id=c.claim_id, issue_type="reported_limitation", severity="unknown", origin="author_reported", rationale=lim,
                                evidence_ids=ev, uncertainty="Severity not assessed; this is the paper's own statement, stored on the claim."))
        if not any((v or "").strip() for v in c.context.values()):
            out.append(Critique(claim_id=c.claim_id, issue_type="missing_context", severity="low", origin="reviewer_concern",
                                rationale="No dataset, population, task or setting is stated, so this claim cannot be safely compared with or merged into others.",
                                evidence_ids=[], uncertainty="Context may exist in the full text; only the stored claim was inspected."))
        if c.claim_kind == "analyst_interpretation":
            out.append(Critique(claim_id=c.claim_id, issue_type="interpretation_not_author_stated", severity="low", origin="reviewer_concern",
                                rationale="Claim is the analyst's interpretation, not a statement the authors made.", evidence_ids=[],
                                uncertainty="Interpretation may still be well supported; it is labelled so readers can weigh it."))
    return out


def evaluate(counts: dict, *, mode: str = "fixture") -> EvaluationPayload:
    """Operational metrics only (what the pipeline did), never accuracy: there is no labeled relation benchmark yet."""
    n = counts["claims"]
    rel = counts["relations_by_type"]
    metric = lambda name, value, unit, size=n: Metric(name=name, value=float(value), sample_size=size, unit=unit)
    metrics = [metric("current_pass_claims", n, "claims"), metric("current_relations", sum(rel.values()), "relations", sum(rel.values())),
               metric("stale_relations", counts["stale"], "relations", counts["stale"]),
               metric("unresolved_contradictions", counts["unresolved"], "relations", rel.get("DIRECT_CONTRADICTION", 0)),
               metric("ambiguous_pairs", rel.get("AMBIGUOUS", 0), "relations", sum(rel.values())),
               metric("contextual_differences", rel.get("CONTEXTUAL_DIFFERENCE", 0), "relations", sum(rel.values()))]
    lims = ["Operational counts only: no relation accuracy is claimed. Overlap thresholds are uncalibrated until a human-labeled relation benchmark exists."]
    if mode == "fixture":
        lims.insert(0, "Fixture run on synthetic data: not evidence about real literature.")
    return EvaluationPayload(kind="evaluation", mode=mode, metrics=metrics, limitations=lims)


def propose(ev: EvaluationPayload) -> OptimizationPayload | None:
    """At most one proposal, never applied: it waits for the owner's approval. None when the metrics suggest nothing."""
    m = {x.name: x.value for x in ev.metrics}
    if m.get("ambiguous_pairs"):
        return OptimizationPayload(kind="optimization", status="awaiting_approval",
                                   hypothesis="Calibrating the overlap thresholds on a human-labeled relation set would turn AMBIGUOUS pairs into correct relations without false merges.",
                                   experiment="Label a held-out sample of candidate claim pairs (grouped by paper), then sweep the BORDERLINE/STRONG thresholds on the calibration split only.",
                                   acceptance_criteria=["false-merge rate 0 on the held-out split", "sample size at least 30 labeled pairs per reported metric"],
                                   rollback_plan="Keep the current thresholds; nothing is changed by this proposal until the owner approves and the experiment passes.")
    if m.get("unresolved_contradictions"):
        return OptimizationPayload(kind="optimization", status="awaiting_approval",
                                   hypothesis="A budgeted semantic judge on comparable-context contradictions would resolve some without human review.",
                                   experiment="Run the local model as Judge on labeled contradiction candidates; compare with human labels on the calibration split.",
                                   acceptance_criteria=["no false 'resolved' outcomes on the held-out split", "spend stays within the approved budget"],
                                   rollback_plan="Leave contradictions unresolved and routed to human review (current behaviour).")
    return None
