"""Response models: they make docs/openapi.json a precise, typed contract for the dashboard (types are generated from it). Every field is something
the server really read from the database or computed in code; there are no defaults that would invent a status or a number."""
from __future__ import annotations
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel


class Meta(BaseModel):
    mode: Literal["local", "fixture_demo", "public_demo"]
    label: str
    local_only: bool
    api_version: str
    demo_available: bool = False  # true when visitors may read the synthetic demo project without signing in
    research_enabled: bool = True  # false on the public demo: no run can be started on this server


class ProjectCreated(BaseModel):
    project_id: UUID
    status: str


class ProjectSummary(BaseModel):
    project_id: UUID
    title: str
    status: str
    active_plan_version: int | None
    created_at: datetime


class ProjectList(BaseModel):
    projects: list[ProjectSummary]


class StoppingOut(BaseModel):
    """Whether another run is needed under the ACTIVE approved plan. Only target_papers is enforced by code (see `enforced`)."""
    target_papers: int
    verified_papers: int
    target_met: bool
    unfinished: list[str]
    runs_needed: bool
    reason: str | None
    blocked_by: str | None = None  # "daily_cap" | "target_slots" when work remains but nothing can be admitted now
    admission: dict[str, int | str | None] = {}  # accepted_today, daily_cap, open_slots, queued_papers, rejected_papers, timezone
    criteria: list[str]
    enforced: list[str]
    note: str


class ProjectStatus(BaseModel):
    project_id: UUID
    title: str | None
    status: str
    active_plan_version: int | None
    coverage: dict[str, Any]
    stopping: StoppingOut | None


class PlanVersionOut(BaseModel):
    version: int
    state: Literal["pending", "approved", "rejected"]
    question: str
    scope: str
    approved_sources: list[str]
    allow_preprints: bool
    target_papers: int
    daily_cap: int
    max_search_attempts: int
    max_debate_rounds: int
    budget_microusd: int
    timezone: str
    report_language: str
    stopping_criteria: list[str]
    approved_by: str | None
    approved_at: datetime | None


class PlanVersionList(BaseModel):
    versions: list[PlanVersionOut]


class VersionOut(BaseModel):
    version: int


class DecisionOut(BaseModel):
    decision: Literal["approved", "rejected"]


class RunSummary(BaseModel):
    run_id: UUID
    plan_version: int
    status: str
    trigger_kind: str
    triggered_at: datetime
    completed_at: datetime | None


class RunList(BaseModel):
    runs: list[RunSummary]


class RunStatus(RunSummary):
    tasks: dict[str, int]


class RunStarted(BaseModel):
    run_id: UUID
    status: str


class TaskActivity(BaseModel):
    run_id: UUID
    task_id: UUID
    agent: str
    task_type: str
    status: str
    retry_count: int
    max_retries: int
    model_id: str | None
    model_call: bool  # False: a code-only role, no model was called
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None
    actual_microusd: int | None
    usage_state: str | None


class Activity(BaseModel):
    by_agent: dict[str, dict[str, int]]
    tasks: list[TaskActivity]
    truncated: bool


class CitationOut(BaseModel):
    claim_id: UUID
    verification_id: UUID
    evidence_id: UUID


class StatementBasisOut(BaseModel):
    claim_id: UUID
    claim_type: str
    quote: str
    context: dict[str, Any]
    quantities: list[str]
    limitations: list[str]
    uncertainty: str


class StatementOut(BaseModel):
    kind: str
    text: str
    citations: list[CitationOut]
    basis: list[StatementBasisOut] = []


class ReportOut(BaseModel):
    report_id: UUID
    run_id: UUID
    status: str
    stale: bool
    markdown: str | None
    statements: list[StatementOut]
    disclosures: list[str]


class UsageOut(BaseModel):
    provider_calls: int
    input_tokens: int
    output_tokens: int
    actual_microusd: int
    median_latency_ms: int
    models: list[str]


class MetricOut(BaseModel):
    name: str
    value: float | None
    unit: str
    sample_size: int
    limitation: str | None


class EvaluationOut(BaseModel):
    mode: str            # as recorded
    display_mode: str    # what it really was: 'live' (local model on real papers) or 'fixture' (synthetic)
    models: list[str]
    note: str | None
    metrics: list[MetricOut]
    limitations: list[str]


class RelationsOut(BaseModel):
    current_by_type: dict[str, int]
    stale: int


class MetricsOut(BaseModel):
    runs: dict[str, int]
    tasks: dict[str, int]
    usage: UsageOut
    decisions: dict[str, int]
    critiques: int
    pending_optimization_proposals: int
    latest_evaluation: EvaluationOut | None
    relations: RelationsOut
    coverage: dict[str, Any]
    disclosures: list[str]


class PaperRef(BaseModel):
    paper_id: UUID
    title: str
    url: str
    publication_year: int | None
    publication_type: str


class EvidenceOut(BaseModel):
    evidence_id: UUID
    locator: str
    access_level: str
    source_url: str
    content: str


class VerificationOut(BaseModel):
    verification_id: UUID
    verdict: str
    rationale: str
    verifier_model: str | None


class ClaimDetail(BaseModel):
    claim_id: UUID
    statement: str
    claim_kind: str
    claim_type: str
    quote: str
    context: dict[str, Any]
    limitations: list[str]
    uncertainty: str
    paper: PaperRef
    evidence: list[EvidenceOut]
    verification: VerificationOut | None


class ContradictionClaim(BaseModel):
    claim_id: UUID
    quote: str
    context: dict[str, Any]
    paper: PaperRef
    limitations: list[str]
    uncertainty: str


class ContradictionSide(BaseModel):
    """claim_id/quote/paper describe the first claim; `claims` lists EVERY claim (and so every paper and quote) on this side."""
    claim_id: UUID
    statement: str
    quote: str
    context: dict[str, Any]
    paper: PaperRef
    limitations: list[str]
    claims: list[ContradictionClaim]


class DecisionRef(BaseModel):
    relation_id: UUID
    outcome: str
    rationale: str | None


class ContradictionOut(BaseModel):
    pair_id: str
    relation_id: UUID
    relation_ids: list[UUID]
    label: str
    rationale: str
    left: ContradictionSide
    right: ContradictionSide
    decision: str | None
    decision_rationale: str | None
    decisions: list[DecisionRef]
    dissent: list[dict[str, Any]]


class ContradictionList(BaseModel):
    items: list[ContradictionOut]
    disclosures: list[str]


# ---- Stage 14: model routing and providers (no field here can carry a secret) ------------------------------------------------------
class AssignmentOut(BaseModel):
    provider: str
    model_id: str
    price_in_microusd_per_mtok: int
    price_out_microusd_per_mtok: int
    max_output_tokens: int


class RoutingVersionOut(BaseModel):
    version: int
    mode: Literal["local", "cloud", "hybrid"]
    assignments: dict[str, AssignmentOut]
    paid: bool
    status: str
    proposed_by: str
    created_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    approved_plan_version: int | None
    approved_budget_microusd: int | None


class ProviderOut(BaseModel):
    name: str
    kind: Literal["local", "paid"]
    configured: bool  # a key is stored (paid) / no key needed (local)
    key_source: str | None  # "stored" | "environment" | None; the key itself is never returned


class RoutingState(BaseModel):
    effective: Literal["local", "cloud", "hybrid"]
    is_default: bool
    active: RoutingVersionOut | None
    versions: list[RoutingVersionOut]
    default_assignments: dict[str, AssignmentOut]
    agents: list[str]
    plan_version: int | None
    plan_budget_microusd: int | None
    approval_current: bool | None  # paid routing only: does the approval still match the active plan version and budget?
    providers: list[ProviderOut]
    can_manage_keys: bool
    disclosures: list[str]


class ProviderList(BaseModel):
    providers: list[ProviderOut]
    can_manage_keys: bool
    disclosures: list[str]


# ---- Stage 15: scheduling eligibility (read-only) ----------------------------------------------------------------------------------
class EligibilityCheck(BaseModel):
    name: str
    ok: bool
    detail: str
    code: str | None  # why it failed (None when ok)


class EligibilityOut(BaseModel):
    """Would a scheduled run do real work now? Computed from persisted state; nothing is started."""
    eligible: bool
    reason_code: str | None
    reason: str | None
    checks: list[EligibilityCheck]
    local_default: bool  # True: local inference at $0; False: an approved paid routing is in force
    would_resume: bool  # an interrupted run exists and would be resumed from its checkpoint
    schedule_key: str | None  # one per project per plan-timezone day; the server uses it as the run's idempotency key


# ------------------------------------------------------------------ accounts (Stage 18)
class AuthUser(BaseModel):
    user_id: str
    email: str
    display_name: str


class AccountNotice(BaseModel):
    """What an account request did, truthfully. `simulated` is true when the server is in local test mode: the message was written to a local folder and
    NOTHING was sent. It is never true that a message was delivered to an inbox: even over SMTP the most that is known is that the mail server accepted it."""
    status: Literal["verification_required", "reset_requested", "verified", "password_changed"]
    mail_mode: Literal["local_test", "smtp", "brevo_api"] | None = None
    simulated: bool | None = None
    note: str


class LoginOut(BaseModel):
    user: AuthUser
    csrf_token: str
    expires_at: str


class SessionOut(BaseModel):
    authenticated: bool
    user: AuthUser | None = None
    csrf_token: str | None = None
    expires_at: str | None = None
    mail_mode: Literal["local_test", "smtp", "brevo_api"] | None = None
