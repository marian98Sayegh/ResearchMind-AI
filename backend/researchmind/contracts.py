"""V2.1 typed contracts. Validation here is structural; authorization and database-state checks live in the controller."""
import hashlib
import re
from collections.abc import Iterable
from datetime import date, time
from enum import StrEnum
from typing import Annotated, Literal, Union
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, HttpUrl, field_validator, model_validator

Text = Annotated[str, Field(min_length=1)]
Nonnegative = Annotated[int, Field(ge=0, strict=True)]
Positive = Annotated[int, Field(gt=0, strict=True)]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


def content_sha256(text: str) -> str:
    """Hash of the exact stored text (UTF-8). The database CHECK uses the same definition."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_ws(s: str) -> str:
    return " ".join(s.split())


class Agent(StrEnum):
    ORCHESTRATOR = "orchestrator"
    RESEARCH = "research"
    ANALYSIS = "analysis"
    VERIFICATION = "verification"
    REDUNDANCY = "redundancy"
    CONTRADICTION = "contradiction"
    CRITIC = "critic"
    SYNTHESIS = "synthesis"
    EVALUATION = "evaluation"
    OPTIMIZATION = "optimization"


class Status(StrEnum):
    """Outcome of one agent task (Result.status). Distinct from the per-claim Verdict."""
    SUCCESS = "SUCCESS"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    RETRYABLE_ERROR = "RETRYABLE_ERROR"
    FATAL_ERROR = "FATAL_ERROR"
    SKIPPED = "SKIPPED"


class Verdict(StrEnum):
    """Per-claim verification verdict (stored in verifications). A verification task whose
    payload contains FAIL or NEEDS_REVIEW verdicts still has Status.SUCCESS: the task ran correctly."""
    PASS = "PASS"
    FAIL = "FAIL"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class TaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    NEEDS_REVIEW = "needs_review"


def task_state_for(status: Status, retry_count: int, max_retries: int) -> TaskState:
    """The single Status -> TaskState mapping. retry_count = retries already used."""
    if status is Status.SUCCESS:
        return TaskState.SUCCEEDED
    if status in (Status.NEEDS_REVIEW, Status.INSUFFICIENT_EVIDENCE):
        return TaskState.NEEDS_REVIEW
    if status is Status.RETRYABLE_ERROR:
        return TaskState.QUEUED if retry_count < max_retries else TaskState.FAILED
    if status is Status.FATAL_ERROR:
        return TaskState.FAILED
    return TaskState.SKIPPED


class Plan(Contract):
    question: Text
    scope: Text
    approved_sources: Annotated[list[Text], Field(min_length=1)]
    allow_preprints: bool
    target_papers: Positive
    daily_cap: Positive
    max_search_attempts: Positive
    max_debate_rounds: Nonnegative
    budget_microusd: Nonnegative  # lifetime ceiling for the project; a new plan version changes the ceiling, not spent amounts
    timezone: Text
    report_language: Text
    schedule_time: time | None = None
    stopping_criteria: Annotated[list[Text], Field(min_length=1)]
    date_from: date | None = None
    date_to: date | None = None
    max_task_retries: Nonnegative = 2
    max_concurrency: Positive = 2
    model_policy: Text = "default"

    @field_validator("timezone")
    @classmethod
    def validate_zone(cls, v):
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError("IANA timezone required") from e
        return v

    @model_validator(mode="after")
    def dates_ordered(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from after date_to")
        return self


class Ref(Contract):
    kind: Literal["paper", "claim", "evidence", "relation", "report"]
    id: UUID


class Envelope(Contract):
    project_id: UUID
    run_id: UUID
    task_id: UUID
    agent_id: Agent
    plan_version: Positive
    sop_version: Text
    instruction_version: Text
    output_schema_version: Literal["1.0"] = "1.0"


class Task(Envelope):
    task_type: Text
    objective: Text
    scope: Text
    approved_sources: list[Text]
    allowed_tools: list[Text]
    input_refs: list[Ref]
    checkpoint_version: Nonnegative
    deadline: AwareDatetime
    estimated_microusd: Nonnegative
    reserved_microusd: Nonnegative
    retry_count: Nonnegative
    max_retries: Nonnegative
    model_id: str | None = None
    evidence_snapshot: Text

    @model_validator(mode="after")
    def validate_retry_budget(self):
        if self.retry_count > self.max_retries:
            raise ValueError("retry limit exceeded")
        if self.estimated_microusd > self.reserved_microusd:
            raise ValueError("insufficient reservation")
        return self


class HelpRequest(Contract):
    target_agent: Agent
    task_type: Text
    input_refs: list[Ref]
    reason: Text
    priority: Literal["low", "normal", "high"]
    estimated_microusd: Nonnegative
    parent_task_id: UUID
    remaining_rounds: Nonnegative


class Usage(Contract):
    """Trusted telemetry from the provider adapter, never from model output. None = unknown (not zero)."""
    model_id: str | None = None
    input_tokens: Nonnegative | None = None
    output_tokens: Nonnegative | None = None
    latency_ms: Nonnegative | None = None
    actual_microusd: Nonnegative | None = None


class Error(Contract):
    code: Text
    summary: Text


class Evidence(Contract):
    evidence_id: UUID
    paper_id: UUID
    access_level: Literal["E1", "E2", "E3"]
    source_url: HttpUrl
    locator: Text
    content: Text
    retrieved_at: AwareDatetime
    content_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

    @model_validator(mode="after")
    def hash_matches_content(self):
        if self.content_hash != content_sha256(self.content):
            raise ValueError("content_hash does not match content")
        return self


class Candidate(Contract):
    paper_id: UUID
    title: Text
    source: Text
    source_record_id: Text
    doi: str | None = None
    authors: list[str] = Field(default_factory=list)
    publication_year: Annotated[int, Field(ge=1000, le=9999)] | None = None
    publication_type: Literal["peer_reviewed", "preprint", "other", "unknown"]
    canonical_url: HttpUrl
    access_level: Literal["E0", "E1", "E2", "E3"]
    evidence: list[Evidence] = Field(default_factory=list)
    relevance_reason: Text

    @model_validator(mode="after")
    def check_evidence(self):
        if self.access_level == "E0" and self.evidence:
            raise ValueError("E0 cannot contain evidence")
        if self.access_level != "E0" and not self.evidence:
            raise ValueError("accessible evidence required")
        if any(x.paper_id != self.paper_id for x in self.evidence):
            raise ValueError("wrong paper evidence")
        if self.evidence and max(x.access_level for x in self.evidence) != self.access_level:
            raise ValueError("access level mismatch")
        return self


class Quantity(Contract):
    name: Text
    value: float = Field(allow_inf_nan=False)
    unit: Text
    denominator: str | None = None
    raw_text: Text  # exact text in the evidence the number was read from


CLAIM_NS = uuid5(NAMESPACE_URL, "https://researchmind.local/claims")


ClaimType = Literal["empirical_finding", "background", "method_contribution", "unclassified"]


class Claim(Contract):
    claim_id: UUID
    paper_id: UUID
    statement: Text
    claim_kind: Literal["author_report", "analyst_interpretation", "derived"]
    claim_type: ClaimType = "unclassified"  # a result of THIS study, background the authors cite, or their method; unclassified = never recorded
    evidence_ids: Annotated[list[UUID], Field(min_length=1)]
    context: dict[str, str | None]
    limitations: list[Text]
    uncertainty: Text
    quote: Text  # verbatim passage from the cited evidence; checked in code
    quantities: list[Quantity] = Field(default_factory=list)
    derivation: str | None = None  # required when claim_kind == "derived"

    @model_validator(mode="after")
    def check_claim(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate evidence ids")
        if self.claim_kind == "derived" and not (self.derivation or "").strip():
            raise ValueError("derived claim needs derivation")
        return self


def deterministic_claim_id(paper_id: UUID, statement: str, evidence_ids: Iterable[UUID]) -> UUID:
    """Same paper + statement + evidence always yields the same ID, so re-runs are idempotent."""
    ev = ",".join(sorted(str(e) for e in evidence_ids))
    return uuid5(CLAIM_NS, f"{paper_id}|{_norm_ws(statement)}|{ev}")


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# Words that widen a claim's scope. If the claim uses one that the cited evidence never uses, the claim says more than the evidence does.
_SCOPE = re.compile(r"\b(generali[sz]\w*|always|never|universal\w*|regardless)\b", re.I)
# Universal quantifier + what it ranges over ("all LLMs", "every debate", "any other setting"). A COUNT after it ("all six datasets") is a bounded scope.
_QUANT = re.compile(r"\b(all|every|each|any)\s+(?:(?:of\s+)?(?:the|these|those)\s+)?(other\s+)?([\w-]+)", re.I)
_COUNT_WORDS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                                                "eighteen nineteen twenty".split())}
REVIEW_TAG = "needs review: "  # problems carrying this tag are unsupported universal claims: flagged for a human, not proven wrong


def _stem(w: str) -> str:
    w = w.lower()
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def _numbers(text: str) -> set[str]:
    return {format(float(n), "g") for n in _NUMBER.findall(text.replace(",", ""))}


def check_claim_grounding(claim: Claim, evidence: Iterable[Evidence]) -> list[str]:
    """Code-level checks of a claim against stored evidence. Returns problems; empty list = grounded.
    Whitespace-normalised, case-sensitive substring match; says nothing about whether the claim is true."""
    by_id = {e.evidence_id: e for e in evidence}
    problems = []
    cited = []
    for eid in claim.evidence_ids:
        e = by_id.get(eid)
        if e is None or e.paper_id != claim.paper_id:
            problems.append(f"unknown or cross-paper evidence {eid}")
        else:
            cited.append(_norm_ws(e.content))
    if cited and not any(_norm_ws(claim.quote) in c for c in cited):
        problems.append("quote not found in cited evidence")
    for q in claim.quantities:
        if cited and not any(_norm_ws(q.raw_text) in c for c in cited):
            problems.append(f"quantity '{q.name}' raw_text not found in cited evidence")
        nums = _numbers(q.raw_text)  # an invented quantity: raw_text without a number, or a value that is not the number in raw_text
        if not nums:
            problems.append(f"quantity '{q.name}' raw_text contains no number")
        elif not any(abs(q.value - float(n)) < 1e-9 or abs(q.value * 100 - float(n)) < 1e-9 for n in nums):
            problems.append(f"quantity '{q.name}' value {q.value} does not match its raw_text")
    if cited and claim.claim_kind != "derived":  # derived claims state their own derivation instead
        text = " ".join(cited)
        for n in sorted(_numbers(claim.statement) - _numbers(text)):
            problems.append(f"number {n} in the claim does not appear in the cited evidence")
        low = text.lower()
        ev_nums = _numbers(text) | {_COUNT_WORDS[w] for w in re.findall(r"[a-z]+", low) if w in _COUNT_WORDS}
        for m in sorted({m.lower() for m in _SCOPE.findall(claim.statement)}):
            if not re.search(rf"\b{re.escape(m)}", low):
                problems.append(f"{REVIEW_TAG}claim widens the scope ('{m}') beyond the cited evidence")
        for q, other, word in _QUANT.findall(claim.statement):
            q, w = q.lower(), word.lower()
            if w.isdigit() or w in _COUNT_WORDS:  # bounded ("all six datasets"): valid if the evidence states that count
                if format(float(w if w.isdigit() else _COUNT_WORDS[w]), "g") not in ev_nums:
                    problems.append(f"count '{w}' after '{q}' does not appear in the cited evidence")
                continue
            tail = (r"other\s+" if other else "") + re.escape(_stem(w))
            if not re.search(rf"\b{q}\s+(?:(?:of\s+)?(?:the|these|those)\s+)?{tail}", low):
                problems.append(f"{REVIEW_TAG}claim widens the scope ('{q} {w}') beyond the cited evidence")
    return problems


def split_problems(problems: Iterable[str]) -> tuple[list[str], list[str]]:
    """(hard, review). Hard problems prove the claim ungrounded (FAIL); review problems only flag an unsupported universal claim for a human."""
    hard, review = [], []
    for p in problems:
        (review if p.startswith(REVIEW_TAG) else hard).append(p)
    return hard, review


class Verification(Contract):
    claim_id: UUID
    verdict: Verdict
    evidence_ids: list[UUID]
    rationale: Text

    @model_validator(mode="after")
    def pass_requires_evidence(self):
        if self.verdict == Verdict.PASS and not self.evidence_ids:
            raise ValueError("PASS requires evidence")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate evidence ids")
        return self


REDUNDANCY_TYPES = frozenset({"PARAPHRASE", "PARTIAL_OVERLAP", "INDEPENDENT_REPLICATION", "NOT_REDUNDANT", "IDENTICAL_WORDING", "AMBIGUOUS"})
CONTRADICTION_TYPES = frozenset({"AGREEMENT", "DIRECT_CONTRADICTION", "CONTEXTUAL_DIFFERENCE", "COMPLEMENTARY", "INSUFFICIENT_COMPARABILITY"})
RelationType = Literal["AGREEMENT", "DIRECT_CONTRADICTION", "CONTEXTUAL_DIFFERENCE", "COMPLEMENTARY", "INSUFFICIENT_COMPARABILITY",
                       "PARAPHRASE", "PARTIAL_OVERLAP", "INDEPENDENT_REPLICATION", "NOT_REDUNDANT", "IDENTICAL_WORDING", "AMBIGUOUS"]


class Relation(Contract):
    """Symmetric relation; claim IDs are stored in canonical (left < right) order, matching the DB CHECK."""
    left_claim_id: UUID
    right_claim_id: UUID
    relation_type: RelationType
    rationale: Text
    context_comparison: dict[str, str]

    @model_validator(mode="before")
    @classmethod
    def canonical_order(cls, data):
        if isinstance(data, dict):
            l, r = data.get("left_claim_id"), data.get("right_claim_id")
            try:
                lu, ru = UUID(str(l)), UUID(str(r))
            except ValueError:
                return data
            if lu > ru:
                data = {**data, "left_claim_id": r, "right_claim_id": l}
        return data

    @model_validator(mode="after")
    def different_claims(self):
        if self.left_claim_id == self.right_claim_id:
            raise ValueError("self comparison")
        return self


class Critique(Contract):
    claim_id: UUID
    issue_type: Text
    severity: Literal["low", "medium", "high", "unknown"]
    origin: Literal["author_reported", "reviewer_concern"]
    rationale: Text
    evidence_ids: list[UUID]
    uncertainty: Text

    @model_validator(mode="after")
    def author_reported_needs_evidence(self):
        if self.origin == "author_reported" and not self.evidence_ids:
            raise ValueError("author-reported limitation must cite evidence")
        return self


class Citation(Contract):
    claim_id: UUID
    verification_id: UUID
    evidence_id: UUID


CITED_KINDS = frozenset({"finding", "divergent_finding", "background", "unclassified_claim"})
StatementKind = Literal["finding", "divergent_finding", "background", "unclassified_claim", "hypothesis", "limitation", "coverage_note"]


class StatementBasis(Contract):
    """What the cited claim actually reported, written by code from the stored claim (never by the model), so a paraphrase cannot drop it."""
    claim_id: UUID
    claim_type: ClaimType
    quote: Text
    context: dict[str, str | None]
    quantities: list[str] = Field(default_factory=list)
    limitations: list[Text] = Field(default_factory=list)
    uncertainty: Text


class Statement(Contract):
    kind: StatementKind
    text: Text
    citations: list[Citation] = Field(default_factory=list)
    basis: list[StatementBasis] = Field(default_factory=list)

    @model_validator(mode="after")
    def findings_need_citations(self):
        if self.kind in CITED_KINDS and not self.citations:
            raise ValueError(f"{self.kind} statement requires at least one citation")
        return self


# ---- role payloads -------------------------------------------------------------------------------

class OrchestratorPayload(Contract):
    kind: Literal["orchestrator"]
    action: Literal["request_approval", "dispatch", "replan", "pause", "await_closure"]
    reason: Text
    proposal: Plan | None = None

    @model_validator(mode="after")
    def proposal_required(self):
        if self.action in ("request_approval", "replan") and self.proposal is None:
            raise ValueError(f"{self.action} requires a proposal")
        return self


class ResearchPayload(Contract):
    kind: Literal["research"]
    candidates: list[Candidate]
    attempts: Nonnegative
    warnings: list[str]


class AnalysisPayload(Contract):
    kind: Literal["analysis"]
    paper_id: UUID
    depth: Literal["L1", "L2", "L3"]
    summary: Text
    claims: list[Claim]

    @model_validator(mode="after")
    def same_paper(self):
        if any(c.paper_id != self.paper_id for c in self.claims):
            raise ValueError("cross-paper claim")
        return self


class VerificationPayload(Contract):
    kind: Literal["verification"]
    verifications: list[Verification]


class RedundancyPayload(Contract):
    kind: Literal["redundancy"]
    relations: list[Relation]
    synthesis_recommendation: Text

    @model_validator(mode="after")
    def only_redundancy_types(self):
        if any(r.relation_type not in REDUNDANCY_TYPES for r in self.relations):
            raise ValueError("non-redundancy relation type")
        return self


class ContradictionPayload(Contract):
    kind: Literal["contradiction"]
    relations: list[Relation]
    dispute_requires_review: bool

    @model_validator(mode="after")
    def only_comparison_types(self):
        if any(r.relation_type not in CONTRADICTION_TYPES for r in self.relations):
            raise ValueError("non-comparison relation type")
        return self


class CriticPayload(Contract):
    kind: Literal["critic"]
    critiques: list[Critique]


class SynthesisPayload(Contract):
    kind: Literal["synthesis"]
    statements: Annotated[list[Statement], Field(min_length=1)]
    status: Literal["draft", "partial"]

    @property
    def citations(self) -> list[Citation]:
        seen: dict[Citation, None] = {}
        for s in self.statements:
            for c in s.citations:
                seen.setdefault(c)
        return list(seen)


_HEADINGS = (("finding", "Findings (results of the studies)"), ("divergent_finding", "Divergent findings"),
             ("background", "Background and method statements (stated by the authors; not results of the study)"),
             ("unclassified_claim", "Unclassified claims (claim type was not recorded)"),
             ("hypothesis", "Hypotheses (unverified, not findings)"), ("limitation", "Limitations"),
             ("coverage_note", "Search coverage"))


def render_markdown(p: SynthesisPayload) -> str:
    """Report text is rendered from structured statements, so every finding carries its citations."""
    out = [f"_Status: {p.status}_"]
    for kind, title in _HEADINGS:
        items = [s for s in p.statements if s.kind == kind]
        if items:
            out += ["", f"## {title}"]
            for s in items:
                refs = "".join(f" [C:{c.claim_id.hex[:8]}/E:{c.evidence_id.hex[:8]}]" for c in s.citations)
                out.append(f"- {s.text}{refs}")
                for b in s.basis:
                    ctx = "; ".join(f"{k}={v}" for k, v in b.context.items() if v) or "none reported"
                    out.append(f"  - C:{b.claim_id.hex[:8]} ({b.claim_type}) author wording: \"{b.quote}\"; reported context: {ctx}"
                               + (f"; quantities: {', '.join(b.quantities)}" if b.quantities else "")
                               + (f"; limitations: {'; '.join(b.limitations)}" if b.limitations else ""))
    return "\n".join(out) + "\n"


class Metric(Contract):
    name: Text
    value: float | None = Field(default=None, allow_inf_nan=False)
    sample_size: Nonnegative
    unit: Text
    limitation: str | None = None

    @model_validator(mode="after")
    def unknown_needs_reason(self):
        if self.value is None and not (self.limitation or "").strip():
            raise ValueError("unknown metric value needs a limitation")
        return self


class EvaluationPayload(Contract):
    kind: Literal["evaluation"]
    mode: Literal["fixture", "live", "matched_benchmark"]
    metrics: list[Metric]
    limitations: list[Text]

    @model_validator(mode="after")
    def fixture_is_labelled(self):
        if self.mode == "fixture" and not self.limitations:
            raise ValueError("fixture results must state they are synthetic")
        return self


class OptimizationPayload(Contract):
    kind: Literal["optimization"]
    hypothesis: Text
    experiment: Text
    acceptance_criteria: Annotated[list[Text], Field(min_length=1)]
    rollback_plan: Text
    status: Literal["draft", "awaiting_approval"]


Payload = Annotated[Union[OrchestratorPayload, ResearchPayload, AnalysisPayload, VerificationPayload, RedundancyPayload,
                          ContradictionPayload, CriticPayload, SynthesisPayload, EvaluationPayload, OptimizationPayload],
                    Field(discriminator="kind")]


class Result(Envelope):
    status: Status
    payload: Payload | None = None
    evidence_refs: list[Ref] = Field(default_factory=list)
    uncertainty: str | None = None
    warnings: list[str] = Field(default_factory=list)
    proposed_next_actions: list[HelpRequest] = Field(default_factory=list)
    usage: Usage | None = None
    error: Error | None = None

    @model_validator(mode="after")
    def role_and_status(self):
        if self.payload is not None and self.payload.kind != self.agent_id.value:
            raise ValueError("payload role mismatch")
        if self.status == Status.SUCCESS and (self.payload is None or self.error is not None):
            raise ValueError("success requires payload, no error")
        if self.status in (Status.RETRYABLE_ERROR, Status.FATAL_ERROR):
            if self.error is None:
                raise ValueError("error status requires details")
            if self.payload is not None:
                raise ValueError("error status must not carry a payload")
        return self


def validate_correlation(task: Task, result: Result) -> None:
    """Controller-side: reject responses for another task/version before persistence."""
    for key in Envelope.model_fields:
        if getattr(task, key) != getattr(result, key):
            raise ValueError(f"mismatched {key}")
    if any(req.parent_task_id != task.task_id for req in result.proposed_next_actions):
        raise ValueError("help request has wrong parent task")
