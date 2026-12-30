"""Model-facing output schemas. Models return judgments and short handles (E1, C3), never UUIDs, hashes,
usage or cost; code resolves handles to stored IDs and rejects any handle it did not issue.
Only the roles used in the first vertical slice have DTOs here; the rest follow with their roles."""
import re
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from .contracts import (AnalysisPayload, Citation, Claim, Quantity, Statement, StatementKind, SynthesisPayload,
                        Text, Verdict, Verification, VerificationPayload, deterministic_claim_id)

EvidenceHandle = Annotated[str, Field(pattern=r"^E[0-9]{1,4}$")]
ClaimHandle = Annotated[str, Field(pattern=r"^C[0-9]{1,4}$")]


class LLMModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class QuantityOut(LLMModel):
    name: Text
    value: float = Field(allow_inf_nan=False)
    unit: Text
    denominator: str | None = None
    raw_text: Text


class AnalysisClaimOut(LLMModel):
    statement: Text
    claim_kind: Literal["author_report", "analyst_interpretation", "derived"]
    claim_type: Literal["empirical_finding", "background", "method_contribution"]
    evidence: Annotated[list[EvidenceHandle], Field(min_length=1)]
    quote: Text
    context: dict[str, str | None]
    limitations: list[Text]
    uncertainty: Text
    quantities: list[QuantityOut] = Field(default_factory=list)
    derivation: str | None = None


class AnalysisOut(LLMModel):
    depth: Literal["L1", "L2", "L3"]
    summary: Text
    claims: list[AnalysisClaimOut]


class VerificationItemOut(LLMModel):
    claim: ClaimHandle
    verdict: Verdict
    evidence: list[EvidenceHandle]
    rationale: Text


class VerificationOut(LLMModel):
    items: list[VerificationItemOut]


class StatementOut(LLMModel):
    kind: StatementKind
    text: Text
    claims: list[ClaimHandle] = Field(default_factory=list)


class SynthesisOut(LLMModel):
    statements: Annotated[list[StatementOut], Field(min_length=1)]


def _lookup(handles: dict[str, UUID], handle: str, what: str) -> UUID:
    try:
        return handles[handle]
    except KeyError:
        raise ValueError(f"unknown {what} handle {handle}") from None


# A statement that describes how a REVIEW was done (its scope, corpus size, search or inclusion method) is the authors' method, not a measured
# result, whatever the model called it. Conservative: only unmistakable review-methodology wording is reclassified.
_REVIEW_METHOD = re.compile(
    r"\b(?:we|this (?:paper|survey|review|article))\s+(?:systematically\s+)?(?:review(?:s|ed)?|survey(?:s|ed)?|synthesi[sz]e[sd]?|screen(?:s|ed)?|collect(?:s|ed)?)"
    r"\b[^.]{0,80}?\b(?:studies|papers|articles|publications)\b"
    r"|\b(?:systematic|literature|scoping|mapping)\s+(?:literature\s+)?(?:review|survey|study)\b"
    r"|\b\d[\d,]*\s+(?:primary|included|selected|reviewed|surveyed)\s+(?:studies|papers|articles|works)\b"
    r"|\b(?:inclusion|exclusion)\s+criteria\b|\bsearch(?:ed)?\s+(?:strategy|string|protocol)\b", re.I)
# A sweeping statement about the whole field or literature, with no measured quantity, is the authors' conclusion, not an experiment.
_FIELD_WIDE = re.compile(r"\b(?:the (?:field|literature|community|research area|area)|existing (?:work|research|approaches|studies|methods)|"
                         r"most (?:studies|work|approaches|systems|papers)|prior work|current (?:research|approaches|practice))\b", re.I)


def classify_claim(claim_type: str, statement: str, quote: str, has_quantities: bool) -> str:
    """Code's last word on claim_type. Never turns something INTO an empirical finding; only demotes unsupported ones."""
    if claim_type != "empirical_finding":
        return claim_type
    text = f"{statement} {quote}"
    if _REVIEW_METHOD.search(text):
        return "method_contribution"
    if not has_quantities and _FIELD_WIDE.search(statement):
        return "background"
    return claim_type


_WORD = re.compile(r"[a-z0-9][a-z0-9.\-]*", re.I)


def ground_context(context: dict, evidence: str) -> dict:
    """Keep a reported-context entry only when the evidence itself states it: the value's text occurs there, or every distinctive word
    of it does. Anything else is dropped, so missing context stays missing (never invented, never guessed)."""
    low = evidence.lower()
    words = set(w.lower().rstrip(".-") for w in _WORD.findall(evidence))
    out = {}
    for k, v in context.items():
        if not v or not str(v).strip():
            continue
        v = str(v).strip()
        toks = [w.lower().rstrip(".-") for w in _WORD.findall(v) if len(w) > 2 or any(ch.isdigit() for ch in w)]
        if v.lower() in low or (toks and all(t in words or t in low for t in toks)):
            out[k] = v
    return out


def resolve_analysis(out: AnalysisOut, *, paper_id: UUID, evidence_handles: dict[str, UUID],
                     evidence_text: dict[str, str] | None = None) -> AnalysisPayload:
    claims = []
    for c in out.claims:
        ev = [_lookup(evidence_handles, h, "evidence") for h in c.evidence]
        ctx = c.context
        if evidence_text is not None:
            ctx = ground_context(c.context, "\n".join(evidence_text.get(h, "") for h in c.evidence))
        claims.append(Claim(
            claim_id=deterministic_claim_id(paper_id, c.statement, ev), paper_id=paper_id, statement=c.statement,
            claim_kind=c.claim_kind, claim_type=classify_claim(c.claim_type, c.statement, c.quote, bool(c.quantities)), evidence_ids=ev, context=ctx, limitations=c.limitations,
            uncertainty=c.uncertainty, quote=c.quote, quantities=[Quantity(**q.model_dump()) for q in c.quantities],
            derivation=c.derivation))
    return AnalysisPayload(kind="analysis", paper_id=paper_id, depth=out.depth, summary=out.summary, claims=claims)


def resolve_verification(out: VerificationOut, *, claim_handles: dict[str, UUID],
                         evidence_handles: dict[str, UUID]) -> VerificationPayload:
    items = [Verification(claim_id=_lookup(claim_handles, i.claim, "claim"), verdict=i.verdict,
                          evidence_ids=[_lookup(evidence_handles, h, "evidence") for h in i.evidence],
                          rationale=i.rationale) for i in out.items]
    return VerificationPayload(kind="verification", verifications=items)


def resolve_synthesis(out: SynthesisOut, *, status: Literal["draft", "partial"],
                      citation_index: dict[str, list[Citation]]) -> SynthesisPayload:
    """citation_index maps claim handle -> citations built from current PASS verifications only,
    so a claim without one cannot be cited."""
    statements = []
    for s in out.statements:
        cites = []
        for h in s.claims:
            if h not in citation_index:
                raise ValueError(f"claim {h} is not verified and cannot be cited")
            cites.extend(citation_index[h])
        statements.append(Statement(kind=s.kind, text=s.text, citations=cites))
    return SynthesisPayload(kind="synthesis", statements=statements, status=status)
