"""Controller: the only component that writes. Each public method is ONE database transaction (all-or-nothing) and
never spans a provider call. Gates here are conventional code; agents can only propose (TaskSpec / HelpRequest)."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4
from psycopg import errors as pg
from .contracts import (AnalysisPayload, Agent, Citation, Claim, ContradictionPayload, CriticPayload, EvaluationPayload, Evidence, OptimizationPayload, HelpRequest, Plan, RedundancyPayload, Ref, ResearchPayload, Result, SynthesisPayload,
                        Task, TaskState, Usage, Verdict, VerificationPayload, check_claim_grounding, task_state_for, validate_correlation)
from .errors import (BudgetExceeded, IdempotencyConflict, InvalidState, InvalidTask, ReportValidationError, ResearchDisabled, ProviderKeyMissing, RoutingNotApproved, RoutingRefused, RunBlocked, StoppingCriteriaMet, Unauthorized)
from .relations import claim_content_key, group_contradictions
from .repository import Repository, RunHandle, connect, report_basis, task_id_for

# Provisional least-privilege policy (tune when roles are implemented): tools each role may be given, and which roles
# a role may ask for help from. Anything outside it is rejected before queuing.
ROLE_TOOLS = {
    Agent.ORCHESTRATOR: frozenset(),
    Agent.RESEARCH: frozenset({"search", "fetch_abstract", "fetch_fulltext"}),
    Agent.ANALYSIS: frozenset({"read_evidence"}),
    Agent.VERIFICATION: frozenset({"read_evidence", "numeric_check"}),
    Agent.REDUNDANCY: frozenset({"embedding_search"}),
    Agent.CONTRADICTION: frozenset({"embedding_search", "read_evidence"}),
    Agent.CRITIC: frozenset({"read_evidence"}),
    Agent.SYNTHESIS: frozenset({"read_verified"}),
    Agent.EVALUATION: frozenset({"read_metrics"}),
    Agent.OPTIMIZATION: frozenset({"read_metrics"}),
}
HELP_TARGETS = {
    Agent.ANALYSIS: {Agent.RESEARCH, Agent.VERIFICATION}, Agent.VERIFICATION: {Agent.RESEARCH},
    Agent.CONTRADICTION: {Agent.RESEARCH, Agent.VERIFICATION, Agent.CRITIC}, Agent.CRITIC: {Agent.RESEARCH, Agent.CONTRADICTION},
    Agent.REDUNDANCY: {Agent.CONTRADICTION}, Agent.SYNTHESIS: {Agent.RESEARCH, Agent.VERIFICATION},
}


@dataclass(frozen=True)
class Principal:
    """Authenticated caller. Authentication itself is a placeholder until stage 9."""
    user_id: str
    scope: str | None = None  # a project-scoped scheduler token: the one project id it may act on (and only for scheduling calls)
    kind: str = "token"       # 'token' (bearer: API clients, n8n) or 'session' (a signed-in account); a session user_id is the account's uuid


@dataclass(frozen=True)
class TaskSpec:
    agent: Agent
    task_type: str
    objective: str
    scope: str
    evidence_snapshot: str
    estimated_microusd: int
    deadline: datetime
    approved_sources: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    input_refs: list[Ref] = field(default_factory=list)
    model_id: str | None = None
    parent_task_id: UUID | None = None


@dataclass(frozen=True)
class StartResult:
    status: Literal["started", "resumed", "duplicate_in_progress", "duplicate_completed", "busy"]
    run_id: UUID
    handle: RunHandle | None = None


@dataclass(frozen=True)
class Claimed:
    tasks: list[Task]
    paused_for_budget: bool = False
    blocked_for_reconciliation: bool = False  # paid work is withheld while an uncertain charge is unresolved


FIXTURE_NOTE = "Fixture run on synthetic data: not evidence about real literature."


def _evaluation_view(ev: dict | None, models: list[str]) -> dict | None:
    """The stored evaluation with an honest origin. `mode` is what was recorded. Runs made by an earlier version of the local pipeline were recorded as
    'fixture' although a real local model produced them; when the project's usage names a non-fixture model, the view says so (display_mode) and drops the
    synthetic-data limitation that does not apply. The stored row is never changed."""
    if ev is None:
        return None
    real = [m for m in models if not m.startswith("fixture")]
    mislabeled = ev["mode"] == "fixture" and bool(real)
    limits = [x for x in ev["limitations"] if not (mislabeled and x == FIXTURE_NOTE)]
    return {"mode": ev["mode"], "display_mode": "live" if mislabeled else ev["mode"], "models": models,
            "note": ("Recorded as 'fixture' by an earlier version of the pipeline, but this project's runs used " + ", ".join(real) +
                     " on papers from free sources. Treat it as a live local run; the stored record is unchanged.") if mislabeled else None,
            "metrics": ev["metrics"], "limitations": limits}


def _count_types(rows) -> dict:
    out: dict = {}
    for r in rows:
        out[r["relation_type"]] = out.get(r["relation_type"], 0) + 1
    return out


class Controller:
    def __init__(self, dsn: str, *, lease_ttl: timedelta = timedelta(minutes=5), sop_version: str = "2.1", research_enabled: bool = True):
        self.dsn, self.lease_ttl, self.sop_version = dsn, lease_ttl, sop_version
        self.research_enabled = research_enabled  # False on the public demo: start_run refuses, whatever calls it (API, script, scheduler)

    def ping(self) -> bool:
        """Readiness: can a connection be opened and a trivial query answered?"""
        with self._tx() as r:
            r.conn.execute("SELECT 1")
        return True

    @contextmanager
    def _tx(self):
        conn = connect(self.dsn)
        try:
            with conn.transaction():
                yield Repository(conn)
        finally:
            conn.close()

    # ================================================================ projects, plans, approval
    @staticmethod
    def _owned(r: Repository, who: Principal, project_id, lock=False):
        p = r.project(project_id, lock=lock)
        if p is None or p["owner_id"] != who.user_id:
            raise Unauthorized("project not found or not owned by caller")  # same answer for both: no existence leak
        return p

    def _with_idem(self, who: Principal, idem, work):
        """Run `work(r)` -> JSON-able dict in one transaction. With idem = (key, request_hash) the answer is stored in that same transaction,
        so a retry replays it instead of repeating the work; the same key with a different body is refused. Returns (response, replayed)."""
        for _ in range(3):
            try:
                with self._tx() as r:
                    if idem is not None:
                        row = r.idem_get(who.user_id, idem[0])
                        if row:
                            if row["request_hash"] != idem[1]:
                                raise IdempotencyConflict("idempotency key already used for a different request")
                            return row["response"], True
                    out = work(r)
                    if idem is not None:
                        r.idem_put(who.user_id, idem[0], idem[1], out)
                    return out, False
            except pg.UniqueViolation:  # a concurrent duplicate committed first: this attempt rolled back; read its answer next time round
                continue
        raise InvalidState("could not complete the request after concurrent duplicates; retry")

    def create_project(self, who: Principal, title: str, plan: Plan, *, idem=None) -> UUID:
        def work(r):
            pid = uuid4()
            r.insert_project(pid, who.user_id, title)
            r.insert_plan(pid, 1, plan)
            r.set_project_status(pid, "AWAITING_APPROVAL")
            return {"project_id": str(pid)}
        return UUID(self._with_idem(who, idem, work)[0]["project_id"])

    def propose_plan_version(self, who: Principal, project_id, plan: Plan, *, idem=None) -> int:
        """A changed plan is a new version; it has no effect until the owner approves it."""
        def work(r):
            self._owned(r, who, project_id, lock=True)
            v = r.next_plan_version(project_id)
            r.insert_plan(project_id, v, plan)
            return {"version": v}
        return self._with_idem(who, idem, work)[0]["version"]

    def approve_plan(self, who: Principal, project_id, version: int, *, approve: bool, idem=None) -> None:
        """Explicit owner decision only; there is no implicit approval. Approval activates the version and sets the
        lifetime budget ceiling (never below what is already reserved or spent)."""
        def work(r):
            self._owned(r, who, project_id, lock=True)
            row = r.plan_row(project_id, version)
            if row is None or row["approved_at"] is not None:
                raise InvalidState("plan version is unknown or already decided")
            first = r.project(project_id)["active_plan_version"] is None
            kind = "plan_approval" if first else "scope_change"
            if not approve:
                r.approval_event(project_id, kind, version, who.user_id, False)
                return {"decision": "rejected"}
            plan = r.plan(project_id, version)
            b = r.budget(project_id)
            if b and plan.budget_microusd < b["reserved_microusd"] + b["confirmed_spend_microusd"]:
                raise InvalidState("budget ceiling below amount already reserved or spent")
            r.approve_plan_row(project_id, version, who.user_id)
            r.set_ceiling(project_id, plan.budget_microusd)
            r.approval_event(project_id, kind, version, who.user_id, True)
            return {"decision": "approved"}
        self._with_idem(who, idem, work)

    # ================================================================ model routing (Stage 14)
    def routing_state(self, who: Principal, project_id) -> dict:
        """The approved routing (None = the default: local, $0), every proposed/decided version, and the plan figures an approval is tied to."""
        with self._tx() as r:
            p = self._owned(r, who, project_id)
            plan = r.plan(project_id, p["active_plan_version"]) if p["active_plan_version"] is not None else None
            return {"active": r.active_routing(project_id), "versions": r.routing_versions(project_id),
                    "plan_version": p["active_plan_version"], "plan_budget_microusd": plan.budget_microusd if plan else None}

    def propose_routing(self, who: Principal, project_id, cfg, *, idem=None) -> int:
        """A proposal changes nothing: it is only used after the owner approves it, and a paid one needs the confirmations below."""
        def work(r):
            self._owned(r, who, project_id, lock=True)
            return {"version": r.insert_routing(project_id, cfg.model_dump(mode="json"), cfg.paid, who.user_id)}
        return self._with_idem(who, idem, work)[0]["version"]

    def decide_routing(self, who: Principal, project_id, version: int, *, approve: bool, confirm_paid: bool = False,
                       confirm_budget_microusd: int | None = None, idem=None) -> str:
        """Explicit owner decision. A paid configuration is approved only with confirm_paid AND the exact plan budget it will run under."""
        from .routing import RoutingConfig, assert_routed_plan
        def work(r):
            p = self._owned(r, who, project_id, lock=True)
            row = r.routing_row(project_id, version, lock=True)
            if row is None or row["status"] != "proposed":
                raise InvalidState("routing version is unknown or already decided")
            if not approve:
                r.decide_routing(project_id, version, False, who.user_id)
                r.approval_event(project_id, "routing_approval", p["active_plan_version"], who.user_id, False, f"routing v{version} rejected")
                return {"decision": "rejected"}
            cfg = RoutingConfig(mode=row["mode"], assignments=row["assignments"])
            plan_v = p["active_plan_version"]
            budget = None
            if cfg.paid:
                if plan_v is None:
                    raise InvalidState("paid routing needs an approved plan")
                plan = r.plan(project_id, plan_v)
                if not confirm_paid:
                    raise InvalidState("paid providers need your explicit confirmation (confirm_paid)")
                if confirm_budget_microusd != plan.budget_microusd:
                    raise InvalidState("confirm the exact plan budget this routing will run under (confirm_budget_microusd)")
                try:
                    assert_routed_plan(plan, cfg)
                except Exception as e:  # noqa: BLE001
                    raise InvalidState(f"paid routing is not allowed under this plan: {e}") from None
                budget = plan.budget_microusd
            r.decide_routing(project_id, version, True, who.user_id, plan_v if cfg.paid else None, budget)
            note = f"routing v{version} ({cfg.mode}; paid providers: {', '.join(cfg.paid_providers) or 'none'}; budget {budget})"
            r.approval_event(project_id, "routing_approval", plan_v, who.user_id, True, note)
            return {"decision": "approved"}
        return self._with_idem(who, idem, work)[0]["decision"]

    def routing_for_run(self, who: Principal, project_id):
        """The approved config this project's runs must use, or None for the default local pipeline. A paid approval is valid only for the
        plan version and budget it was confirmed under; anything else refuses the run (it never degrades to another provider)."""
        from .routing import RoutingConfig
        with self._tx() as r:
            p = self._owned(r, who, project_id)
            row = r.active_routing(project_id)
            if row is None:
                return None
            cfg = RoutingConfig(mode=row["mode"], assignments=row["assignments"])
            if cfg.paid:
                plan = r.plan(project_id, p["active_plan_version"]) if p["active_plan_version"] is not None else None
                if plan is None or row["approved_plan_version"] != p["active_plan_version"] or row["approved_budget_microusd"] != plan.budget_microusd:
                    raise RoutingNotApproved("the paid routing approval does not match the active plan version and budget; approve it again")
            return cfg

    # ================================================================ scheduled runs (Stage 15)
    def schedule_eligibility(self, who: Principal, project_id) -> dict:
        """Read-only. Would a scheduled run do real work right now? Every check is derived from persisted state in code; the first failing
        check is the reason. Nothing is started, reserved or written. `schedule_key` is one key per project per plan-timezone day, so a
        repeated trigger the same day replays the first answer and can never start a second run."""
        from .routing import RoutingConfig
        with self._tx() as r:
            p = self._owned(r, who, project_id)
            if who.scope is not None and who.scope != str(project_id):
                raise Unauthorized("token is scoped to another project")
            checks: list[dict] = []
            add = lambda name, ok, detail, code=None: checks.append({"name": name, "ok": ok, "detail": detail, "code": None if ok else (code or name)})
            active = p["status"] == "ACTIVE" and p["active_plan_version"] is not None
            add("approved_active_plan", active, "project is ACTIVE with an approved plan" if active else f"project is {p['status']}; runs need an ACTIVE, approved project", "not_active")
            if not active:
                return {"eligible": False, "reason_code": "not_active", "reason": checks[-1]["detail"], "checks": checks, "local_default": True,
                        "would_resume": False, "schedule_key": None}
            plan = r.plan(project_id, p["active_plan_version"])
            day = r._one("SELECT local_day(%s, clock_timestamp()) AS d", (project_id,))["d"]
            key = f"sched-{project_id}-{day.isoformat()}"
            open_ = r.open_run(project_id)
            resume = bool(open_ and open_["takeable"])
            add("no_overlapping_run", not open_ or resume,
                "no run is in progress" if not open_ else ("an interrupted run will be resumed from its checkpoint" if resume else "another run is in progress (lease held)"), "run_in_progress")
            same_today = r.run_by_key(project_id, key)
            add("not_already_started_today", not same_today or same_today["status"] in ("queued", "running"),
                "no scheduled run has finished today" if not same_today else f"today's scheduled run is {same_today['status']}", "already_ran_today")
            st = self._stopping(r, project_id, p["active_plan_version"])
            add("stopping_and_daily_cap", st["runs_needed"], "target not met and work can proceed" if st["runs_needed"] else st["reason"],
                st["blocked_by"] or "stopping_criteria_met")
            b = r.budget(project_id)
            if plan.budget_microusd == 0:
                add("budget", True, "budget $0: local inference only")
            else:
                ok = bool(b) and b["headroom"] > 0 and not b["reconciliation_required"]
                add("budget", ok, f"headroom {b['headroom']} micro-USD of {b['ceiling_microusd']}" if b else "no budget account", "budget_exhausted")
            row = r.active_routing(project_id)
            paid = bool(row and row["paid"])
            if paid:
                cur = row["approved_plan_version"] == p["active_plan_version"] and row["approved_budget_microusd"] == plan.budget_microusd
                add("routing", cur, "paid routing approved for this plan and budget" if cur else "the paid-routing approval no longer matches the plan; approve it again", "routing_not_approved")
            else:
                add("routing", True, "local inference (the default), $0")
            bad = next((c for c in checks if not c["ok"]), None)
            return {"eligible": bad is None, "reason_code": bad["code"] if bad else None, "reason": bad["detail"] if bad else None, "checks": checks,
                    "local_default": not paid, "would_resume": resume, "schedule_key": key}

    # ================================================================ run lifecycle: idempotency, leases, recovery
    def start_run(self, who: Principal, project_id, idem_key: str, *, worker_id: str, trigger_kind: str = "manual") -> StartResult:
        """Idempotent. Repeated webhook (same key) or an overlapping trigger never creates a second live run; a run whose
        lease expired is taken over (new epoch) and its in-flight work is reconciled."""
        if not self.research_enabled:
            raise ResearchDisabled("research execution is disabled on this server")
        with self._tx() as r:
            proj = self._owned(r, who, project_id, lock=True)  # serializes concurrent triggers for the project
            if proj["status"] != "ACTIVE" or proj["active_plan_version"] is None:
                raise InvalidState(f"project is {proj['status']}; runs need an ACTIVE, approved project")
            same = r.run_by_key(project_id, idem_key)
            if same and same["status"] not in ("queued", "running"):
                return StartResult("duplicate_completed", same["run_id"])
            open_ = same or r.open_run(project_id)
            if open_ and not open_["takeable"]:
                return StartResult("duplicate_in_progress" if same else "busy", open_["run_id"])
            if open_:
                kind, run_id = "resumed", open_["run_id"]
                r.recover_tasks(project_id, run_id)
                r.uncertain_run_usage(project_id, run_id)
            else:
                st = self._stopping(r, project_id, proj["active_plan_version"])
                if not st["runs_needed"]:
                    raise (RunBlocked if st["blocked_by"] else StoppingCriteriaMet)(st["reason"])  # a new run would change nothing
                kind, run_id = "started", r.create_run(project_id, proj["active_plan_version"], idem_key, trigger_kind)
            epoch = r.acquire_lease(project_id, run_id, worker_id, self.lease_ttl)
            return StartResult(kind, run_id, RunHandle(project_id, run_id, worker_id, epoch))

    def resume_project(self, who: Principal, project_id, *, note: str = "") -> str:
        """Owner-only recovery from PAUSED_BUDGET. It does not raise the ceiling (approve a higher-budget plan version for that);
        it only reactivates the project once approved headroom exists, and records the decision in the approval trail."""
        with self._tx() as r:
            proj = self._owned(r, who, project_id, lock=True)
            if proj["status"] != "PAUSED_BUDGET":
                raise InvalidState(f"project is {proj['status']}, not paused for budget")
            b = r.budget(project_id)
            if b is None or b["headroom"] <= 0:
                raise InvalidState("no approved budget headroom: approve a plan version with a higher budget first")
            r.set_project_status(project_id, "ACTIVE", only_from=["PAUSED_BUDGET"])
            r.approval_event(project_id, "limit_extension", proj["active_plan_version"], who.user_id, True, note or "resumed after budget pause")
            return "ACTIVE"

    def heartbeat(self, h: RunHandle) -> None:
        with self._tx() as r:
            r.renew_lease(h, self.lease_ttl)

    def commit_run(self, h: RunHandle, final_status: Literal["committed", "partial", "blocked", "failed"], state: dict, next_action: dict) -> int:
        """Checkpoint + release in one transaction. A stale worker is refused; a failure leaves the previous checkpoint and
        the run unchanged. 'committed' is refused while any task is still queued or running."""
        with self._tx() as r:
            r.assert_lease(h)
            if final_status == "committed" and r.open_task_count(h.project_id, h.run_id):
                raise InvalidState("cannot commit a run with queued or running tasks; use 'partial'")
            version = r.add_checkpoint(h, state, next_action)
            r.release_run(h, final_status)
            return version

    @staticmethod
    def _stopping(r: Repository, project_id, plan_version) -> dict:
        """Is another run needed? Enforced in code: the approved plan's target (verified papers) and whether unfinished work remains.
        The plan's free-text stopping criteria are shown to the owner but cannot be machine-checked, so they are NOT enforced."""
        plan = r.plan(project_id, plan_version)
        verified = r.verified_paper_count(project_id)
        passed = r.passed_claims(project_id)
        rep = r.latest_report(project_id)
        unfinished = []
        if r.papers_to_analyze(project_id):
            unfinished.append("papers still to analyse")
        if r.claims_to_verify(project_id):
            unfinished.append("claims still to verify")
        if passed and report_basis(passed, [x["relation_id"] for x in r.relations_split(project_id)[0]]) != ((rep or {}).get("content") or {}).get("basis"):
            unfinished.append("the report is missing or out of date")
        met = verified >= plan.target_papers
        needed = not met or bool(unfinished)
        reason = None if needed else (f"target reached: {verified} of {plan.target_papers} verified paper(s), and nothing is unfinished. "
                                      "Approve a plan version with a higher target to continue.")
        a = r.admission(project_id, plan)
        blocked_by = None
        if needed and not unfinished and a["queued_papers"] > 0:  # only queued papers can add work, and none can be admitted now
            if a["accepted_today"] >= plan.daily_cap:
                blocked_by = "daily_cap"
                reason = (f"daily cap reached: {a['accepted_today']} of {plan.daily_cap} paper(s) accepted today ({plan.timezone}). "
                          f"{a['queued_papers']} queued paper(s) can be admitted when the next day starts; {verified} of {plan.target_papers} verified so far.")
            elif a["open_slots"] <= 0:
                blocked_by = "target_slots"
                reason = (f"all {plan.target_papers} target slot(s) are held by accepted papers that are not rejected, "
                          f"and {verified} are verified; {a['queued_papers']} paper(s) stay queued.")
            needed = blocked_by is None
        return {"target_papers": plan.target_papers, "verified_papers": verified, "target_met": met, "unfinished": unfinished, "runs_needed": needed,
                "reason": reason, "blocked_by": blocked_by, "admission": {k: a[k] for k in ("accepted_today", "daily_cap", "open_slots", "queued_papers", "rejected_papers", "timezone")}, "criteria": [str(x) for x in plan.stopping_criteria], "enforced": ["target_papers"],
                "note": "Only the numeric target is enforced by code; the plan's written stopping criteria are shown for the owner's review."}

    def project_status(self, who: Principal, project_id) -> dict:
        with self._tx() as r:
            p = self._owned(r, who, project_id)
            stopping = self._stopping(r, project_id, p["active_plan_version"]) if p["active_plan_version"] is not None else None
            return {"project_id": str(project_id), "title": p.get("title"), "status": p["status"], "active_plan_version": p["active_plan_version"],
                    "coverage": r.coverage(project_id), "stopping": stopping}

    def list_projects(self, who: Principal) -> list[dict]:
        with self._tx() as r:
            return r.list_projects(who.user_id)

    def plan_versions(self, who: Principal, project_id) -> list[dict]:
        with self._tx() as r:
            self._owned(r, who, project_id)
            rows = r.plan_versions(project_id)
            return [{**x, "stopping_criteria": [str(i) for i in x["stopping_criteria"]]} for x in rows]

    def list_runs(self, who: Principal, project_id) -> list[dict]:
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.runs(project_id)

    def activity(self, who: Principal, project_id) -> dict:
        with self._tx() as r:
            self._owned(r, who, project_id)
            by_agent, tasks, truncated = r.activity(project_id)
            return {"by_agent": by_agent, "tasks": tasks, "truncated": truncated}

    def claim_detail(self, who: Principal, project_id, claim_id) -> dict | None:
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.claim_detail(project_id, claim_id)

    def contradictions(self, who: Principal, project_id) -> list[dict]:
        """Current contradiction candidates, each pair of findings ONCE. Relations pairing the same two findings (identical wording and context on each
        side) are grouped; every claim, paper, quote, limitation, relation and debate decision stays listed. Stale relations are never listed."""
        with self._tx() as r:
            self._owned(r, who, project_id)
            cur, _ = r.relations_split(project_id)
            rels = {x["relation_id"]: x for x in cur if x["relation_type"] == "DIRECT_CONTRADICTION"}
            decisions, details = r.decided_relations(project_id), {}

            def detail(cid):
                if cid not in details:
                    details[cid] = r.claim_detail(project_id, cid)
                return details[cid]

            def side(ids):
                rep = detail(ids[0])
                return {**{k: rep[k] for k in ("claim_id", "statement", "quote", "context", "paper")}, "limitations": list(rep["limitations"]),
                        "claims": [{"claim_id": i, "quote": detail(i)["quote"], "context": detail(i)["context"], "paper": detail(i)["paper"],
                                    "limitations": list(detail(i)["limitations"]), "uncertainty": detail(i)["uncertainty"]} for i in ids]}

            out = []
            key = lambda cid: claim_content_key(detail(cid)["statement"], detail(cid)["context"])
            for g in group_contradictions([(i, x["left_claim_id"], x["right_claim_id"]) for i, x in rels.items()], key):
                decs = [{"relation_id": i, "outcome": decisions[i]["outcome"], "rationale": decisions[i]["rationale"]} for i in g.relation_ids if i in decisions]
                outcomes = {d["outcome"] for d in decs}
                shared = len(decs) == len(g.relation_ids) and len(outcomes) == 1  # a decision is shown only when every underlying pair agrees
                out.append({"pair_id": g.pair_id, "relation_id": g.relation_ids[0], "relation_ids": g.relation_ids, "label": "candidate_contradiction",
                            "rationale": rels[g.relation_ids[0]]["rationale"], "left": side(g.left_claims), "right": side(g.right_claims),
                            "decision": decs[0]["outcome"] if shared else None, "decision_rationale": decs[0]["rationale"] if shared else None, "decisions": decs,
                            "dissent": [x for i in g.relation_ids if i in decisions for x in decisions[i]["dissent"]]})
            return out

    def run_status(self, who: Principal, project_id, run_id) -> dict | None:
        with self._tx() as r:
            self._owned(r, who, project_id)
            row = r.run_summary(project_id, run_id)
            return None if row is None else {**row, "tasks": r.task_counts(project_id, run_id)}

    def operational_metrics(self, who: Principal, project_id) -> dict:
        with self._tx() as r:
            self._owned(r, who, project_id)
            cur, stale = r.relations_split(project_id)
            m = r.operational_metrics(project_id)
            m["latest_evaluation"] = _evaluation_view(m["latest_evaluation"], m["usage"]["models"])
            m["relations"] = {"current_by_type": _count_types(cur), "stale": len(stale)}
            return m

    def last_checkpoint(self, who: Principal, project_id):
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.last_checkpoint(project_id)

    # ================================================================ tasks: authorization, dependencies, scheduling
    def _task_from_row(self, r: Repository, h: RunHandle, row, checkpoint: int) -> Task:
        """The Task exactly as persisted (identity, snapshot, current attempt). Callers' copies are compared against it."""
        run = r.run(h.project_id, h.run_id)
        s = row["input_snapshot"]
        est = s["estimated_microusd"]
        return Task(project_id=h.project_id, run_id=h.run_id, task_id=row["task_id"], agent_id=row["agent_id"], plan_version=run["plan_version"],
                    sop_version=self.sop_version, instruction_version=row["instruction_version"], task_type=row["task_type"],
                    objective=s["objective"], scope=s["scope"], approved_sources=s["approved_sources"], allowed_tools=s["allowed_tools"],
                    input_refs=[Ref(**x) for x in s["input_refs"]], checkpoint_version=checkpoint, deadline=row["deadline"],
                    estimated_microusd=est, reserved_microusd=est, retry_count=row["retry_count"], max_retries=row["max_retries"],
                    model_id=s["model_id"], evidence_snapshot=s["evidence_snapshot"])

    def _verify_running_task(self, r: Repository, h: RunHandle, task: Task):
        """Reject a Task that is not the persisted, currently running attempt (forged fields, stale retry, finished task).
        Returns the persisted task."""
        if task.project_id != h.project_id or task.run_id != h.run_id:
            raise Unauthorized("task belongs to another project or run")
        row = r.task_row(h.project_id, h.run_id, task.task_id, lock=True)
        if row is None:
            raise InvalidTask("unknown task")
        if row["status"] != "running":
            raise InvalidState(f"task is {row['status']}, not running (stale attempt)")
        expected = self._task_from_row(r, h, row, task.checkpoint_version)
        if task != expected:
            diff = [k for k in Task.model_fields if getattr(task, k) != getattr(expected, k)]
            raise InvalidTask(f"task differs from the persisted attempt: {', '.join(diff)}")
        return expected

    def _enqueue(self, r: Repository, h: RunHandle, spec: TaskSpec, depends_on) -> tuple[UUID, bool]:
        proj = r.project(h.project_id)
        if proj["status"] != "ACTIVE":
            raise InvalidState(f"project is {proj['status']}")
        plan = r.plan(h.project_id, r.run(h.project_id, h.run_id)["plan_version"])
        if not set(spec.approved_sources) <= set(plan.approved_sources):
            raise Unauthorized("source outside the approved plan")
        if not set(spec.allowed_tools) <= ROLE_TOOLS[spec.agent]:
            raise Unauthorized(f"tool not permitted for role {spec.agent.value}")
        if r.refs_missing(h.project_id, spec.input_refs):
            raise Unauthorized("reference unknown or outside this project")
        if spec.deadline <= r.now():
            raise InvalidTask("deadline already passed")
        if spec.estimated_microusd > r.headroom(h.project_id):
            raise BudgetExceeded("estimated cost exceeds remaining approved budget")
        if spec.parent_task_id and r.task_row(h.project_id, h.run_id, spec.parent_task_id) is None:
            raise InvalidTask("parent task is not in this run")
        identity = dict(o=spec.objective, s=spec.scope, p=str(spec.parent_task_id or ""), r=sorted(f"{x.kind}:{x.id}" for x in spec.input_refs))
        tid = task_id_for(h.run_id, spec.agent.value, spec.task_type, identity)
        snapshot = dict(objective=spec.objective, scope=spec.scope, approved_sources=spec.approved_sources, allowed_tools=spec.allowed_tools,
                        input_refs=[x.model_dump(mode="json") for x in spec.input_refs], model_id=spec.model_id,
                        evidence_snapshot=spec.evidence_snapshot, estimated_microusd=spec.estimated_microusd)
        created = r.insert_task(h.project_id, h.run_id, tid, spec.agent.value, spec.task_type, snapshot, spec.deadline,
                                plan.max_task_retries, "1", spec.parent_task_id)
        for dep in depends_on:
            self._add_dep(r, h, tid, dep)
        return tid, created

    @staticmethod
    def _add_dep(r, h, task_id, prereq):
        if r.task_row(h.project_id, h.run_id, prereq) is None:
            raise InvalidTask("prerequisite is not in this run")
        try:
            with r.conn.transaction():  # savepoint: a rejected edge must not poison the outer transaction
                r.add_dependency(h.project_id, h.run_id, task_id, prereq)
        except pg.CheckViolation as e:
            raise InvalidTask("dependency would create a cycle") from e

    def enqueue_task(self, h: RunHandle, spec: TaskSpec, depends_on=()) -> tuple[UUID, bool]:
        """Idempotent: the same work in the same run returns the same task id (created=False)."""
        with self._tx() as r:
            r.assert_lease(h)
            return self._enqueue(r, h, spec, depends_on)

    def add_dependency(self, h: RunHandle, task_id: UUID, prerequisite_id: UUID) -> None:
        with self._tx() as r:
            r.assert_lease(h)
            self._add_dep(r, h, task_id, prerequisite_id)

    def submit_help_request(self, h: RunHandle, parent: Task, req: HelpRequest) -> UUID:
        """Agent requests are proposals: rejected if unauthorized, duplicate, cyclic, expired or over budget."""
        with self._tx() as r:
            r.assert_lease(h)
            if req.parent_task_id != parent.task_id or parent.project_id != h.project_id or parent.run_id != h.run_id:
                raise Unauthorized("help request does not belong to this task")
            row = r.task_row(h.project_id, h.run_id, parent.task_id)
            if row is None or row["status"] != "running":
                raise InvalidTask("parent task is not running")
            try:
                parent = self._verify_running_task(r, h, parent)  # from here on only PERSISTED values are used, never the caller's
            except InvalidTask as e:
                raise Unauthorized(f"parent task does not match the persisted attempt: {e}") from e
            if req.target_agent not in HELP_TARGETS.get(parent.agent_id, set()):
                raise Unauthorized(f"{parent.agent_id.value} may not request {req.target_agent.value}")
            if row["deadline"] <= r.now():
                raise InvalidTask("parent task expired")
            chain = {(a["agent_id"], a["task_type"]) for a in r.ancestors(h.project_id, h.run_id, parent.task_id)}
            if (req.target_agent.value, req.task_type) in chain:
                raise InvalidTask("request would repeat an ancestor task (cycle)")
            spec = TaskSpec(agent=req.target_agent, task_type=req.task_type, objective=req.reason, scope=parent.scope,
                            evidence_snapshot=parent.evidence_snapshot, estimated_microusd=req.estimated_microusd, deadline=row["deadline"],
                            approved_sources=list(parent.approved_sources), allowed_tools=sorted(ROLE_TOOLS[req.target_agent]),
                            input_refs=list(req.input_refs), parent_task_id=parent.task_id)
            tid, created = self._enqueue(r, h, spec, ())
            if not created:
                raise InvalidTask("duplicate help request")
            return tid

    def claim_tasks(self, h: RunHandle) -> Claimed:
        """Hand out ready tasks up to the plan's concurrency, reserving each task's estimated cost first. If the budget is
        exhausted the task stays queued and the project pauses (PAUSED_BUDGET); nothing is spent beyond the ceiling."""
        with self._tx() as r:
            r.assert_lease(h)
            run = r.run(h.project_id, h.run_id)
            if r.project(h.project_id)["status"] != "ACTIVE":
                return Claimed([], False)
            plan = r.plan(h.project_id, run["plan_version"])
            r.expire_overdue(h.project_id, h.run_id)
            r.skip_blocked(h.project_id, h.run_id)
            rows = r.claim_tasks(h.project_id, h.run_id, plan.max_concurrency - r.running_count(h.project_id, h.run_id))
            checkpoint = (r.last_checkpoint(h.project_id) or {"version": 0})["version"]
            reconcile = r.budget(h.project_id)["reconciliation_required"]
            tasks, paused, withheld = [], False, []
            for i, row in enumerate(rows):
                est = row["input_snapshot"]["estimated_microusd"]
                if reconcile and est > 0:  # unresolved uncertain charge: no new paid dispatch (free tasks may proceed)
                    withheld.append(row["task_id"])
                    continue
                try:
                    r.reserve(h.project_id, h.run_id, row["task_id"], f"task:{row['task_id']}:{row['retry_count']}", est, "unassigned",
                              model_id=row["input_snapshot"].get("model_id"))  # the model the task was planned for, so usage always names it
                except BudgetExceeded:
                    r.requeue(h.project_id, h.run_id, [x["task_id"] for x in rows[i:] if x["task_id"] not in withheld])
                    r.set_project_status(h.project_id, "PAUSED_BUDGET", only_from=["ACTIVE"])
                    paused = True
                    break
                tasks.append(self._task_from_row(r, h, row, checkpoint))
            if withheld:
                r.requeue(h.project_id, h.run_id, withheld)
            return Claimed(tasks, paused, bool(withheld))

    def complete_task(self, h: RunHandle, task: Task, result: Result, usage: Usage | None = None) -> TaskState:
        """Validate, settle the reservation from trusted usage, and record the outcome in one transaction.
        `usage` comes from application code that measured the provider call (adapter metadata x configured prices); a role's
        Result may not carry usage, so a model can never report its own cost. No usage -> reservation released (no provider
        call). Usage with unknown cost -> 'uncertain' (never $0)."""
        with self._tx() as r:
            r.assert_lease(h)
            if task.project_id != h.project_id or task.run_id != h.run_id:
                raise Unauthorized("task belongs to another project or run")
            try:
                validate_correlation(task, result)
            except ValueError as e:
                raise InvalidTask(str(e)) from e
            if result.usage is not None:
                raise InvalidTask("usage is recorded by trusted application code, never reported by a role")
            self._verify_running_task(r, h, task)
            if usage is not None and usage.model_id and task.model_id and usage.model_id != task.model_id:
                raise InvalidTask("usage was measured for a different model than the task's")
            state = task_state_for(result.status, task.retry_count, task.max_retries)
            usage_id = r.usage_for_key(h.project_id, f"task:{task.task_id}:{task.retry_count}")
            if usage_id is not None:
                u = usage
                if u is None:
                    r.release_usage(h.project_id, usage_id)
                else:
                    r.settle_usage(h.project_id, usage_id, actual=u.actual_microusd, input_tokens=u.input_tokens,
                                   output_tokens=u.output_tokens, latency_ms=u.latency_ms)
            r.finish_task(h.project_id, h.run_id, task.task_id, state.value, result.model_dump(mode="json"),
                          1 if state is TaskState.QUEUED else 0)
            if state is TaskState.SUCCEEDED and result.payload is not None:
                self._persist(r, h, task, result, usage)  # same transaction: results, settlement and task state commit together
            if state in (TaskState.FAILED, TaskState.SKIPPED):
                r.skip_blocked(h.project_id, h.run_id)
            return state

    def _persist(self, r: Repository, h: RunHandle, task: Task, result: Result, usage: Usage | None) -> None:
        p, pid = result.payload, h.project_id
        if isinstance(p, ResearchPayload):
            plan = r.plan(pid, task.plan_version)
            for c in p.candidates:
                why = None
                if c.source not in plan.approved_sources:
                    why = "source outside the approved plan"
                elif c.publication_type == "preprint" and not plan.allow_preprints:
                    why = "preprints are not allowed by the plan"
                r.insert_candidate(pid, c, reject_reason=why)
            for paper in r.waiting_papers(pid):  # also admits papers queued by an earlier daily cap
                r.accept_paper(pid, paper, plan)
        elif isinstance(p, AnalysisPayload):
            r.insert_analysis(pid, h.run_id, p)
        elif isinstance(p, VerificationPayload):
            model = usage.model_id if usage else None
            for v in p.verifications:
                if v.verdict is Verdict.PASS:  # the controller re-checks grounding itself: a model verdict alone is never enough
                    claim = r.claims(pid, [v.claim_id])[0]
                    problems = check_claim_grounding(claim, r.paper_evidence(pid, claim.paper_id))
                    if problems:
                        raise InvalidTask(f"PASS refused for claim {claim.claim_id}: {'; '.join(problems)}")
                r.insert_verification(pid, h.run_id, v, model=model, instruction_version=task.instruction_version,
                                      evidence_snapshot=task.evidence_snapshot)
        elif isinstance(p, (RedundancyPayload, ContradictionPayload)):
            current = {c["claim_id"]: c["verification_id"] for c in r.passed_claims(pid)}
            for rel in p.relations:
                r.insert_relation(pid, h.run_id, rel, current=current)
        elif isinstance(p, CriticPayload):
            current = {c["claim_id"]: c["verification_id"] for c in r.passed_claims(pid)}
            for crit in p.critiques:
                r.insert_critique(pid, h.run_id, crit, current=current)
        elif isinstance(p, EvaluationPayload):
            r.insert_evaluation(pid, h.run_id, p)
        elif isinstance(p, OptimizationPayload):  # a proposal only: it is never applied, and approval is a separate owner action
            ev = r.run_evaluation(pid, h.run_id)
            if ev is None:
                raise InvalidTask("optimization proposal needs an evaluation from this run")
            r.insert_optimization(pid, ev["evaluation_id"], p)
        elif isinstance(p, SynthesisPayload):
            rid = r.create_report(pid, h.run_id, p, basis=task.evidence_snapshot)
            self._validate_report(r, pid, rid, p)

    def reconcile_usage(self, who: Principal, project_id, usage_id: UUID, *, actual_microusd: int | None = None, no_charge: bool = False) -> str:
        """Resolve an 'uncertain' charge. Give the real amount; or omit it to book the actual cost already preserved on the
        event; or no_charge=True when the provider confirms nothing was billed (refused if a known cost is on record)."""
        with self._tx() as r:
            self._owned(r, who, project_id, lock=True)
            if no_charge:
                r.release_usage(project_id, usage_id)
                return "released"
            if actual_microusd is None and r.known_actual(project_id, usage_id) is None:
                raise InvalidTask("no actual cost is known: pass actual_microusd, or no_charge=True if nothing was billed")
            return r.settle_usage(project_id, usage_id, actual=actual_microusd)

    # ================================================================ quota, cache, reports
    def accept_paper(self, h: RunHandle, paper_id: UUID) -> str:
        with self._tx() as r:
            r.assert_lease(h)
            return r.accept_paper(h.project_id, paper_id, r.plan(h.project_id, r.run(h.project_id, h.run_id)["plan_version"]))

    def cache_get(self, who: Principal, project_id, key: str):
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.cache_get(project_id, key)

    def cache_peek(self, h: RunHandle, key: str):
        """Planning-time lookup: does a live entry exist? Does not count as a served hit."""
        with self._tx() as r:
            r.assert_lease(h)
            return r.cache_get(h.project_id, key, touch=False)

    def cache_lookup(self, h: RunHandle, key: str):
        """Worker-side lookup (cache is checked BEFORE any provider call); requires the live lease."""
        with self._tx() as r:
            r.assert_lease(h)
            return r.cache_get(h.project_id, key)

    def cache_put(self, h: RunHandle, key: str, **kw) -> bool:
        with self._tx() as r:
            r.assert_lease(h)
            return r.cache_put(h.project_id, key, **kw)

    def create_report(self, h: RunHandle, payload: SynthesisPayload) -> UUID:
        with self._tx() as r:
            r.assert_lease(h)
            return r.create_report(h.project_id, h.run_id, payload)

    def validate_report(self, h: RunHandle, report_id: UUID) -> str:
        """Check every citation against CURRENT verification state in one transaction. If any is stale, not PASS,
        unverified, outside the verified evidence or from a retracted paper, nothing is recorded and the report stays draft."""
        with self._tx() as r:
            r.assert_lease(h)
            rep = r.report(h.project_id, report_id, lock=True)
            if rep is None or rep["run_id"] != h.run_id or rep["status"] != "draft":
                raise InvalidState("report is unknown, from another run, or already validated")
            return self._validate_report(r, h.project_id, report_id, SynthesisPayload.model_validate(rep["content"]["synthesis"]))

    @staticmethod
    def _validate_report(r: Repository, pid, report_id, payload: SynthesisPayload) -> str:
        problems = r.citation_problems(pid, payload.citations)
        if problems:
            raise ReportValidationError(problems)
        for c in payload.citations:
            r.insert_citation(pid, report_id, c)
        status = "validated" if payload.status == "draft" else "partial"
        r.set_report_status(pid, report_id, status)
        return status

    # ================================================================ reads for the pipeline (lease) and for the owner
    def plan_for(self, h: RunHandle) -> Plan:
        with self._tx() as r:
            r.assert_lease(h)
            return r.plan(h.project_id, r.run(h.project_id, h.run_id)["plan_version"])

    def work_status(self, h: RunHandle) -> dict:
        """What is unfinished, derived from persisted state (the database, not memory, is the source of truth)."""
        with self._tx() as r:
            r.assert_lease(h)
            plan = r.plan(h.project_id, r.run(h.project_id, h.run_id)["plan_version"])
            return dict(analysis=r.papers_to_analyze(h.project_id), verification=r.claims_to_verify(h.project_id),
                        passed=r.passed_claims(h.project_id), verified_papers=r.verified_paper_count(h.project_id),
                        target=plan.target_papers, queued=r.admission(h.project_id, plan)["queued_papers"], coverage=r.coverage(h.project_id),
                        relation_ids=[x["relation_id"] for x in r.relations_split(h.project_id)[0]])

    def admit_queued(self, h: RunHandle) -> int:
        """Admit papers an earlier cap left queued (their evidence is already stored), under the same daily cap and target slots as a
        search would use. Lets a run make progress without searching again. Returns how many were admitted."""
        with self._tx() as r:
            r.assert_lease(h)
            plan = r.plan(h.project_id, r.run(h.project_id, h.run_id)["plan_version"])
            return sum(r.accept_paper(h.project_id, p, plan) == "accepted" for p in r.waiting_papers(h.project_id))

    def comparison_state(self, h: RunHandle) -> dict:
        """Everything Redundancy/Contradiction/Critic/Synthesis need, from current persisted state only: the PASS claims, the current
        relations (stale ones are excluded and counted), prior decisions and which claims were already critiqued."""
        with self._tx() as r:
            r.assert_lease(h)
            passed = r.passed_claims(h.project_id)
            cur, stale = r.relations_split(h.project_id)
            return dict(claims=r.claims(h.project_id, [p["claim_id"] for p in passed]), verification={p["claim_id"]: p["verification_id"] for p in passed},
                        evidence={p["claim_id"]: p["evidence_ids"] for p in passed}, relations=cur, stale_relations=len(stale),
                        decisions=r.decided_relations(h.project_id), critiqued=r.critiqued_claims(h.project_id), versions=r.version_map(h.project_id))

    def record_debate(self, h: RunHandle, relation_id: UUID, rounds: list, outcome: str, rationale: str, dissent: list) -> bool:
        """Bounded debate on a CURRENT contradiction. The database refuses rounds beyond the approved cap. Idempotent: a relation is decided once."""
        with self._tx() as r:
            r.assert_lease(h)
            cur, _ = r.relations_split(h.project_id)
            if relation_id not in {x["relation_id"] for x in cur}:
                raise InvalidTask("debate on a relation that is not current")
            if relation_id in r.decided_relations(h.project_id):
                return False
            r.insert_debate(h.project_id, h.run_id, relation_id, rounds, outcome, rationale, dissent)
            return True

    def analysis_input(self, h: RunHandle, paper_id: UUID) -> tuple[str, list[Evidence]]:
        with self._tx() as r:
            r.assert_lease(h)
            return r.paper_title(h.project_id, paper_id), r.paper_evidence(h.project_id, paper_id)

    def verification_input(self, h: RunHandle, claim_ids) -> tuple[list[Claim], list[Evidence]]:
        with self._tx() as r:
            r.assert_lease(h)
            claims = r.claims(h.project_id, claim_ids)
            papers = {c.paper_id for c in claims}
            if len(papers) != 1:
                raise InvalidTask("verification input must be claims of exactly one paper")
            return claims, r.paper_evidence(h.project_id, papers.pop())

    def task_counts(self, h: RunHandle) -> dict[str, int]:
        with self._tx() as r:
            r.assert_lease(h)
            return r.task_counts(h.project_id, h.run_id)

    def latest_report(self, who: Principal, project_id):
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.latest_report(project_id)

    def coverage(self, who: Principal, project_id) -> dict:
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.coverage(project_id)

    def report_staleness(self, who: Principal, project_id, report_id: UUID) -> list[dict]:
        """For export gates: a previously validated report is stale if any cited verification has since been superseded."""
        with self._tx() as r:
            self._owned(r, who, project_id)
            return r.citation_problems(project_id, r.report_citations(project_id, report_id))
