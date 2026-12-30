"""SQL layer. Every query is scoped by project_id. The caller owns the transaction (the Controller wraps each
operation in exactly one), so several repository calls commit or roll back together. Rows are dicts."""
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
import psycopg
from psycopg import errors as pg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from .contracts import AnalysisPayload, Candidate, Citation, Claim, Evidence, Plan, Ref, SynthesisPayload, Verification, render_markdown
from .errors import BudgetExceeded, InvalidState, InvalidTask, StaleLease

TASK_NS = uuid5(NAMESPACE_URL, "https://researchmind.local/tasks")
_SEARCH_PATH = " options='-c search_path=researchmind,public'"
_REF_TABLES = {"paper": ("papers", "paper_id"), "claim": ("claims", "claim_id"), "evidence": ("evidence", "evidence_id"),
               "relation": ("claim_relations", "relation_id"), "report": ("reports", "report_id")}
RUN_COLS = ("run_id, plan_version, status, idem_key, lease_owner, lease_epoch, lease_until, "
            "(status = 'queued' OR lease_until IS NULL OR lease_until < clock_timestamp()) AS takeable")


@dataclass(frozen=True)
class RunHandle:
    """Proof of holding a run lease: every write re-checks it in the database."""
    project_id: UUID
    run_id: UUID
    worker_id: str
    epoch: int


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn + _SEARCH_PATH, row_factory=dict_row)


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def task_id_for(run_id: UUID, agent: str, task_type: str, identity: dict) -> UUID:
    """Deterministic: enqueueing the same work twice in a run yields the same task (idempotent)."""
    return uuid5(TASK_NS, f"{run_id}|{agent}|{task_type}|{canonical_json(identity)}")


def normalize_doi(doi: str) -> str:
    d = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d


def report_basis(passed, relation_ids=()) -> str:
    """What a report was built from: current PASS verifications AND current relations. Either changing makes the report stale."""
    return combined_evidence_hash([f"{p['claim_id']}:{p['verification_id']}" for p in passed] + [f"rel:{r}" for r in sorted(map(str, relation_ids))])


def combined_evidence_hash(hashes: Iterable[str]) -> str:
    return hashlib.sha256(",".join(sorted(hashes)).encode()).hexdigest()


def cache_key(*, task_type: str, agent: str, evidence_hash: str, model_id: str | None, instruction_version: str,
              output_schema_version: str, params: dict | None = None) -> str:
    """Same evidence + task + model + instruction/schema version (+ params) -> same key; any change -> new key."""
    return hashlib.sha256(canonical_json(dict(t=task_type, a=agent, e=evidence_hash, m=model_id, i=instruction_version,
                                              s=output_schema_version, p=params or {})).encode()).hexdigest()


class Repository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def _one(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()

    def now(self):
        return self._one("SELECT clock_timestamp() AS t")["t"]

    # ---- projects and plans -------------------------------------------------------------------------------------
    def project(self, pid, lock=False):
        return self._one("SELECT project_id, owner_id, title, status, active_plan_version FROM projects WHERE project_id = %s"
                         + (" FOR UPDATE" if lock else ""), (pid,))

    def set_project_status(self, pid, status, only_from=None):
        self.conn.execute("UPDATE projects SET status = %s WHERE project_id = %s" + (" AND status = ANY(%s)" if only_from else ""),
                          (status, pid, list(only_from)) if only_from else (status, pid))

    def insert_project(self, pid, owner, title):
        self.conn.execute("INSERT INTO projects (project_id, owner_id, title) VALUES (%s, %s, %s)", (pid, owner, title))

    def insert_plan(self, pid, version, plan: Plan):
        data = plan.model_dump()
        data["stopping_criteria"] = Jsonb(data["stopping_criteria"])
        cols = list(data)
        self.conn.execute(f"INSERT INTO plan_versions (project_id, version, {', '.join(cols)}) "
                          f"VALUES (%s, %s, {', '.join(['%s'] * len(cols))})", (pid, version, *data.values()))

    def next_plan_version(self, pid) -> int:
        return self._one("SELECT coalesce(max(version), 0) + 1 AS v FROM plan_versions WHERE project_id = %s", (pid,))["v"]

    def plan_row(self, pid, version):
        return self._one("SELECT approved_at FROM plan_versions WHERE project_id = %s AND version = %s FOR UPDATE", (pid, version))

    def plan(self, pid, version) -> Plan:
        row = self._one(f"SELECT {', '.join(Plan.model_fields)} FROM plan_versions WHERE project_id = %s AND version = %s", (pid, version))
        if row is None:
            raise InvalidState("unknown plan version")
        return Plan.model_validate(row)

    def approve_plan_row(self, pid, version, actor):
        self.conn.execute("UPDATE plan_versions SET approved_by = %s, approved_at = clock_timestamp() "
                          "WHERE project_id = %s AND version = %s", (actor, pid, version))
        self.conn.execute("UPDATE projects SET active_plan_version = %s, status = CASE WHEN status IN ('DRAFT','AWAITING_APPROVAL') "
                          "THEN 'ACTIVE' ELSE status END WHERE project_id = %s", (version, pid))

    def approval_event(self, pid, kind, version, actor, approved, note=None):
        self.conn.execute("INSERT INTO approval_events (project_id, event_id, event_kind, plan_version, actor, approved, note) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s)", (pid, uuid4(), kind, version, actor, approved, note))

    # ---- model routing -----------------------------------------------------------------------------------------
    ROUTING_COLS = ("version, mode, assignments, paid, status, proposed_by, created_at, decided_by, decided_at, approved_plan_version, "
                    "approved_budget_microusd")

    def routing_versions(self, pid) -> list[dict]:
        return self.conn.execute(f"SELECT {self.ROUTING_COLS} FROM model_routing WHERE project_id = %s ORDER BY version", (pid,)).fetchall()

    def routing_row(self, pid, version, lock=False):
        return self._one(f"SELECT {self.ROUTING_COLS} FROM model_routing WHERE project_id = %s AND version = %s" + (" FOR UPDATE" if lock else ""), (pid, version))

    def active_routing(self, pid):
        return self._one(f"SELECT {self.ROUTING_COLS} FROM model_routing WHERE project_id = %s AND status = 'approved'", (pid,))

    def insert_routing(self, pid, cfg, paid: bool, who: str) -> int:
        v = self._one("SELECT coalesce(max(version), 0) + 1 AS v FROM model_routing WHERE project_id = %s", (pid,))["v"]
        self.conn.execute("INSERT INTO model_routing (project_id, version, mode, assignments, paid, proposed_by) VALUES (%s, %s, %s, %s, %s, %s)",
                          (pid, v, cfg["mode"], Jsonb(cfg["assignments"]), paid, who))
        return v

    def decide_routing(self, pid, version, approve: bool, who: str, plan_version=None, budget=None) -> None:
        if approve:
            self.conn.execute("UPDATE model_routing SET status = 'superseded' WHERE project_id = %s AND status = 'approved'", (pid,))
        self.conn.execute("UPDATE model_routing SET status = %s, decided_by = %s, decided_at = clock_timestamp(), approved_plan_version = %s, "
                          "approved_budget_microusd = %s WHERE project_id = %s AND version = %s",
                          ("approved" if approve else "rejected", who, plan_version, budget, pid, version))

    # ---- budget -------------------------------------------------------------------------------------------------
    def budget(self, pid):
        return self._one("SELECT reserved_microusd, confirmed_spend_microusd, ceiling_microusd, reconciliation_required, "
                         "ceiling_microusd - reserved_microusd - confirmed_spend_microusd AS headroom "
                         "FROM budget_accounts WHERE project_id = %s", (pid,))

    def set_ceiling(self, pid, ceiling):
        self.conn.execute("INSERT INTO budget_accounts (project_id, ceiling_microusd) VALUES (%s, %s) "
                          "ON CONFLICT (project_id) DO UPDATE SET ceiling_microusd = EXCLUDED.ceiling_microusd", (pid, ceiling))

    def headroom(self, pid) -> int:
        b = self.budget(pid)
        return b["headroom"] if b else 0

    def reserve(self, pid, run, task, call_key, microusd, provider, model_id=None):
        """Atomic: the conditional UPDATE locks the budget row, so concurrent reservations cannot exceed the ceiling.
        Same call_key twice -> the existing reservation (created=False). Returns (usage_id, created)."""
        usage_id = uuid4()
        ins = self._one("INSERT INTO usage_events (project_id, run_id, task_id, usage_id, provider_call_key, provider, model_id, "
                        "reservation_microusd, state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'reserved') "
                        "ON CONFLICT (project_id, provider_call_key) DO NOTHING RETURNING usage_id",
                        (pid, run, task, usage_id, call_key, provider, model_id, microusd))
        if ins is None:
            return self._one("SELECT usage_id FROM usage_events WHERE project_id = %s AND provider_call_key = %s", (pid, call_key))["usage_id"], False
        ok = self._one("UPDATE budget_accounts SET reserved_microusd = reserved_microusd + %s WHERE project_id = %s "
                       "AND reserved_microusd + confirmed_spend_microusd + %s <= ceiling_microusd RETURNING project_id",
                       (microusd, pid, microusd))
        if ok is None:
            self.conn.execute("DELETE FROM usage_events WHERE project_id = %s AND usage_id = %s", (pid, usage_id))
            raise BudgetExceeded(f"reservation of {microusd} exceeds the approved budget")
        return usage_id, True

    def usage_for_key(self, pid, call_key):
        row = self._one("SELECT usage_id FROM usage_events WHERE project_id = %s AND provider_call_key = %s", (pid, call_key))
        return row["usage_id"] if row else None

    def _open_usage(self, pid, usage_id):
        row = self._one("SELECT reservation_microusd, state, actual_microusd FROM usage_events WHERE project_id = %s AND usage_id = %s FOR UPDATE",
                        (pid, usage_id))
        if row is None or row["state"] not in ("reserved", "uncertain"):
            raise InvalidState("usage event is not open")
        return row

    def known_actual(self, pid, usage_id):
        """Actual cost preserved on an unreconciled usage event (None if the cost is genuinely unknown)."""
        return self._open_usage(pid, usage_id)["actual_microusd"]

    def _refresh_reconciliation(self, pid):
        self.conn.execute("UPDATE budget_accounts SET reconciliation_required = EXISTS (SELECT 1 FROM usage_events "
                          "WHERE project_id = %s AND state = 'uncertain') WHERE project_id = %s", (pid, pid))

    def mark_uncertain(self, pid, usage_id, *, actual=None, input_tokens=None, output_tokens=None, latency_ms=None):
        """Needs reconciliation: keep the reservation counted and flag it. Unknown cost is never zero, and any actual cost,
        token counts or latency already known are preserved on the event (COALESCE never overwrites them with NULL)."""
        self.conn.execute("UPDATE usage_events SET state = 'uncertain', actual_microusd = COALESCE(%s, actual_microusd), "
                          "input_tokens = COALESCE(%s, input_tokens), output_tokens = COALESCE(%s, output_tokens), "
                          "latency_ms = COALESCE(%s, latency_ms) WHERE project_id = %s AND usage_id = %s",
                          (actual, input_tokens, output_tokens, latency_ms, pid, usage_id))
        self.conn.execute("UPDATE budget_accounts SET reconciliation_required = true WHERE project_id = %s", (pid,))
        return "uncertain"

    def settle_usage(self, pid, usage_id, *, actual, input_tokens=None, output_tokens=None, latency_ms=None) -> str:
        u = self._open_usage(pid, usage_id)
        if actual is None:
            actual = u["actual_microusd"]  # a previously preserved real cost, if any
        if actual is None:
            return self.mark_uncertain(pid, usage_id, input_tokens=input_tokens, output_tokens=output_tokens, latency_ms=latency_ms)
        ok = self._one("UPDATE budget_accounts SET reserved_microusd = reserved_microusd - %s, confirmed_spend_microusd = "
                       "confirmed_spend_microusd + %s WHERE project_id = %s AND reserved_microusd + confirmed_spend_microusd - %s + %s "
                       "<= ceiling_microusd RETURNING project_id", (u["reservation_microusd"], actual, pid, u["reservation_microusd"], actual))
        if ok is None:  # real spend above the ceiling cannot be booked silently: keep the known amount and flag it for a human
            return self.mark_uncertain(pid, usage_id, actual=actual, input_tokens=input_tokens, output_tokens=output_tokens, latency_ms=latency_ms)
        self.conn.execute("UPDATE usage_events SET state = 'settled', actual_microusd = %s, input_tokens = %s, output_tokens = %s, "
                          "latency_ms = %s WHERE project_id = %s AND usage_id = %s", (actual, input_tokens, output_tokens, latency_ms, pid, usage_id))
        self._refresh_reconciliation(pid)
        return "settled"

    def release_usage(self, pid, usage_id):
        u = self._open_usage(pid, usage_id)
        if u["actual_microusd"] is not None:
            raise InvalidState("a known actual cost is recorded on this event; settle it instead of releasing")
        self.conn.execute("UPDATE budget_accounts SET reserved_microusd = reserved_microusd - %s WHERE project_id = %s",
                          (u["reservation_microusd"], pid))
        self.conn.execute("UPDATE usage_events SET state = 'released' WHERE project_id = %s AND usage_id = %s", (pid, usage_id))
        self._refresh_reconciliation(pid)

    def uncertain_run_usage(self, pid, run):
        """Recovery: anything reserved by a dead worker may or may not have been charged."""
        n = self.conn.execute("UPDATE usage_events SET state = 'uncertain' WHERE project_id = %s AND run_id = %s AND state = 'reserved'",
                              (pid, run)).rowcount
        if n:
            self.conn.execute("UPDATE budget_accounts SET reconciliation_required = true WHERE project_id = %s", (pid,))
        return n

    # ---- runs and leases ----------------------------------------------------------------------------------------
    def run(self, pid, run_id):
        return self._one(f"SELECT {RUN_COLS} FROM runs WHERE project_id = %s AND run_id = %s", (pid, run_id))

    def run_by_key(self, pid, key):
        return self._one(f"SELECT {RUN_COLS} FROM runs WHERE project_id = %s AND idem_key = %s", (pid, key))

    def open_run(self, pid):
        return self._one(f"SELECT {RUN_COLS} FROM runs WHERE project_id = %s AND status IN ('queued', 'running')", (pid,))

    def create_run(self, pid, plan_version, key, kind) -> UUID:
        rid = uuid4()
        self.conn.execute("INSERT INTO runs (project_id, run_id, plan_version, idem_key, status, trigger_kind) "
                          "VALUES (%s, %s, %s, %s, 'queued', %s)", (pid, rid, plan_version, key, kind))
        return rid

    def _lease(self, sql, params):
        try:
            return self._one(sql, params)
        except pg.ObjectNotInPrerequisiteState as e:
            raise StaleLease(str(e).splitlines()[0]) from e

    def acquire_lease(self, pid, run, worker, ttl: timedelta) -> int:
        return self._lease("SELECT acquire_run_lease(%s, %s, %s, %s) AS epoch", (pid, run, worker, ttl))["epoch"]

    def assert_lease(self, h: RunHandle):
        self._lease("SELECT assert_run_lease(%s, %s, %s, %s)", (h.project_id, h.run_id, h.worker_id, h.epoch))

    def renew_lease(self, h: RunHandle, ttl):
        self._lease("SELECT renew_run_lease(%s, %s, %s, %s, %s)", (h.project_id, h.run_id, h.worker_id, h.epoch, ttl))

    def release_run(self, h: RunHandle, final):
        self._lease("SELECT release_run(%s, %s, %s, %s, %s)", (h.project_id, h.run_id, h.worker_id, h.epoch, final))

    def recover_tasks(self, pid, run) -> int:
        """Tasks a dead worker left running go back to the queue (one retry consumed) or fail when retries are spent."""
        return self.conn.execute(
            "UPDATE tasks SET status = CASE WHEN retry_count < max_retries THEN 'queued' ELSE 'failed' END, "
            "retry_count = LEAST(retry_count + 1, max_retries) WHERE project_id = %s AND run_id = %s AND status = 'running'",
            (pid, run)).rowcount

    # ---- tasks --------------------------------------------------------------------------------------------------
    def insert_task(self, pid, run, task_id, agent, task_type, snapshot, deadline, max_retries, instruction_version, parent) -> bool:
        row = self._one("INSERT INTO tasks (project_id, run_id, task_id, agent_id, task_type, status, parent_task_id, max_retries, "
                        "instruction_version, input_snapshot, deadline) VALUES (%s, %s, %s, %s, %s, 'queued', %s, %s, %s, %s, %s) "
                        "ON CONFLICT (project_id, run_id, task_id) DO NOTHING RETURNING task_id",
                        (pid, run, task_id, agent, task_type, parent, max_retries, instruction_version, Jsonb(snapshot), deadline))
        return row is not None

    def add_dependency(self, pid, run, task, prereq):
        self.conn.execute("INSERT INTO task_dependencies (project_id, run_id, task_id, prerequisite_id) VALUES (%s, %s, %s, %s) "
                          "ON CONFLICT DO NOTHING", (pid, run, task, prereq))

    def task_row(self, pid, run, task_id, lock=False):
        return self._one("SELECT task_id, agent_id, task_type, status, retry_count, max_retries, deadline, parent_task_id, "
                         "input_snapshot, instruction_version FROM tasks WHERE project_id = %s AND run_id = %s AND task_id = %s"
                         + (" FOR UPDATE" if lock else ""), (pid, run, task_id))

    def running_count(self, pid, run) -> int:
        return self._one("SELECT count(*) AS n FROM tasks WHERE project_id = %s AND run_id = %s AND status = 'running'", (pid, run))["n"]

    def open_task_count(self, pid, run) -> int:
        return self._one("SELECT count(*) AS n FROM tasks WHERE project_id = %s AND run_id = %s AND status IN ('queued', 'running')",
                         (pid, run))["n"]

    def skip_blocked(self, pid, run):
        """A queued task whose prerequisite failed or was skipped can never run: skip it (cascades)."""
        while self.conn.execute(
                "UPDATE tasks t SET status = 'skipped' WHERE t.project_id = %s AND t.run_id = %s AND t.status = 'queued' AND EXISTS ("
                "SELECT 1 FROM task_dependencies d JOIN tasks pre ON pre.project_id = d.project_id AND pre.run_id = d.run_id "
                "AND pre.task_id = d.prerequisite_id WHERE d.project_id = t.project_id AND d.run_id = t.run_id AND d.task_id = t.task_id "
                "AND pre.status IN ('failed', 'skipped'))", (pid, run)).rowcount:
            pass

    def expire_overdue(self, pid, run):
        self.conn.execute("UPDATE tasks SET status = 'failed' WHERE project_id = %s AND run_id = %s AND status = 'queued' "
                          "AND deadline <= clock_timestamp()", (pid, run))

    def claim_tasks(self, pid, run, limit):
        """Queued tasks whose prerequisites all succeeded; SKIP LOCKED so concurrent workers never take the same task."""
        if limit <= 0:
            return []
        return self.conn.execute(
            "WITH cand AS (SELECT t.task_id FROM tasks t WHERE t.project_id = %(p)s AND t.run_id = %(r)s AND t.status = 'queued' "
            "AND t.deadline > clock_timestamp() AND NOT EXISTS (SELECT 1 FROM task_dependencies d JOIN tasks pre "
            "ON pre.project_id = d.project_id AND pre.run_id = d.run_id AND pre.task_id = d.prerequisite_id "
            "WHERE d.project_id = t.project_id AND d.run_id = t.run_id AND d.task_id = t.task_id AND pre.status <> 'succeeded') "
            "ORDER BY t.task_id LIMIT %(n)s FOR UPDATE OF t SKIP LOCKED) "
            "UPDATE tasks SET status = 'running' FROM cand WHERE tasks.project_id = %(p)s AND tasks.run_id = %(r)s AND tasks.task_id = cand.task_id "
            "RETURNING tasks.task_id, tasks.agent_id, tasks.task_type, tasks.retry_count, tasks.max_retries, tasks.instruction_version, "
            "tasks.input_snapshot, tasks.deadline, tasks.parent_task_id", dict(p=pid, r=run, n=limit)).fetchall()

    def requeue(self, pid, run, task_ids):
        self.conn.execute("UPDATE tasks SET status = 'queued' WHERE project_id = %s AND run_id = %s AND task_id = ANY(%s)",
                          (pid, run, list(task_ids)))

    def finish_task(self, pid, run, task_id, state, output, retry_inc):
        row = self._one("UPDATE tasks SET status = %s, output = %s, retry_count = retry_count + %s WHERE project_id = %s AND run_id = %s "
                        "AND task_id = %s AND status = 'running' RETURNING task_id", (state, Jsonb(output), retry_inc, pid, run, task_id))
        if row is None:
            raise InvalidState("task is not running")

    def ancestors(self, pid, run, task_id):
        return self.conn.execute(
            "WITH RECURSIVE anc AS (SELECT task_id, parent_task_id, agent_id, task_type FROM tasks WHERE project_id = %(p)s "
            "AND run_id = %(r)s AND task_id = %(t)s UNION ALL SELECT t.task_id, t.parent_task_id, t.agent_id, t.task_type FROM tasks t "
            "JOIN anc ON t.task_id = anc.parent_task_id WHERE t.project_id = %(p)s AND t.run_id = %(r)s) "
            "SELECT agent_id, task_type FROM anc", dict(p=pid, r=run, t=task_id)).fetchall()

    def refs_missing(self, pid, refs: Iterable[Ref]) -> list[Ref]:
        missing = []
        for ref in refs:
            table, col = _REF_TABLES[ref.kind]
            if self._one(f"SELECT 1 AS x FROM {table} WHERE project_id = %s AND {col} = %s", (pid, ref.id)) is None:
                missing.append(ref)
        return missing

    # ---- quota --------------------------------------------------------------------------------------------------
    def accept_paper(self, pid, paper_id, plan: Plan) -> str:
        """Accept a paper under the daily cap (plan-timezone day) and the cumulative target, or queue it.
        The project row lock serializes concurrent acceptors, so the caps cannot be overshot. A preprint/journal
        version of an already accepted study does not consume quota."""
        self.project(pid, lock=True)
        p = self._one("SELECT status, accepted_at, version_of_paper_id, retraction_status FROM papers WHERE project_id = %s "
                      "AND paper_id = %s FOR UPDATE", (pid, paper_id))
        if p is None or p["retraction_status"] == "retracted":
            raise InvalidState("unknown or retracted paper")
        if p["accepted_at"] is not None:
            return "accepted"
        if p["status"] not in ("candidate", "queued"):
            raise InvalidState(f"paper is {p['status']}")
        root = p["version_of_paper_id"] or paper_id
        same_study = self._one("SELECT 1 AS x FROM papers WHERE project_id = %s AND accepted_at IS NOT NULL AND paper_id <> %s "
                               "AND COALESCE(version_of_paper_id, paper_id) = %s", (pid, paper_id, root))
        if same_study is None:
            a = self.admission(pid, plan)
            today, total = a["accepted_today"], a["slots_used"]
            if today >= plan.daily_cap or total >= plan.target_papers:
                self.conn.execute("UPDATE papers SET status = 'queued' WHERE project_id = %s AND paper_id = %s", (pid, paper_id))
                return "queued"
        self.conn.execute("UPDATE papers SET status = 'pending_evidence', accepted_at = clock_timestamp() WHERE project_id = %s AND paper_id = %s",
                          (pid, paper_id))
        return "accepted"

    _REJECTED = ("p.accepted_at IS NOT NULL AND EXISTS (SELECT 1 FROM claims c WHERE c.project_id = p.project_id AND c.paper_id = p.paper_id) "
                 "AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.project_id = p.project_id AND c.paper_id = p.paper_id AND "
                 "(SELECT v.verdict FROM verifications v WHERE v.project_id = c.project_id AND v.claim_id = c.claim_id ORDER BY v.seq DESC LIMIT 1) "
                 "IS DISTINCT FROM 'FAIL')")

    def admission(self, pid, plan: Plan) -> dict:
        """Quota state. The DAILY cap counts every paper accepted today (a rejected paper still used that day's capacity). A TARGET slot is
        held by an accepted study unless verification rejected it: every claim it produced currently FAILs. Such a paper keeps its
        claims, verdicts and history; it simply stops blocking a replacement."""
        r = self._one(
            "SELECT (SELECT count(DISTINCT COALESCE(p.version_of_paper_id, p.paper_id)) FROM papers p WHERE p.project_id = %(p)s "
            "AND p.accepted_at IS NOT NULL AND local_day(p.project_id, p.accepted_at) = local_day(p.project_id, clock_timestamp())) AS accepted_today, "
            "(SELECT count(DISTINCT COALESCE(p.version_of_paper_id, p.paper_id)) FROM papers p WHERE p.project_id = %(p)s "
            f"AND p.accepted_at IS NOT NULL AND p.status <> 'rejected' AND NOT ({self._REJECTED})) AS slots_used, "
            f"(SELECT count(DISTINCT COALESCE(p.version_of_paper_id, p.paper_id)) FROM papers p WHERE p.project_id = %(p)s AND ({self._REJECTED})) AS rejected_papers, "
            "(SELECT count(*) FROM papers p WHERE p.project_id = %(p)s AND p.status IN ('candidate', 'queued') AND p.retraction_status <> 'retracted') AS queued_papers",
            {"p": pid})
        return {**r, "daily_cap": plan.daily_cap, "target": plan.target_papers, "open_slots": max(0, plan.target_papers - r["slots_used"]),
                "timezone": plan.timezone}

    def verified_paper_count(self, pid) -> int:
        """Target progress: studies with at least one claim whose CURRENT verification is PASS (retracted excluded)."""
        return self._one(
            "SELECT count(DISTINCT COALESCE(p.version_of_paper_id, p.paper_id)) AS n FROM papers p JOIN claims c "
            "ON c.project_id = p.project_id AND c.paper_id = p.paper_id WHERE p.project_id = %s AND p.retraction_status <> 'retracted' "
            "AND (SELECT v.verdict FROM verifications v WHERE v.project_id = c.project_id AND v.claim_id = c.claim_id "
            "ORDER BY v.seq DESC LIMIT 1) = 'PASS'", (pid,))["n"]

    # ---- cache --------------------------------------------------------------------------------------------------
    def cache_get(self, pid, key, touch=True):
        """Live entry's output or None. touch=False peeks without counting a hit (used when planning, not serving)."""
        if not touch:
            row = self._one("SELECT output FROM result_cache WHERE project_id = %s AND cache_key = %s "
                            "AND (expires_at IS NULL OR expires_at > clock_timestamp())", (pid, key))
            return row["output"] if row else None
        row = self._one("UPDATE result_cache SET hit_count = hit_count + 1 WHERE project_id = %s AND cache_key = %s "
                        "AND (expires_at IS NULL OR expires_at > clock_timestamp()) RETURNING output", (pid, key))
        return row["output"] if row else None

    def cache_put(self, pid, key, *, task_type, agent, evidence_hash, model_id, instruction_version, output_schema_version, output,
                  ttl: timedelta | None = None) -> bool:
        """Store a result. A live entry is never overwritten (first writer wins); an EXPIRED entry is replaced, otherwise
        its key could never be refreshed. Returns True if this call stored the value."""
        row = self._one("INSERT INTO result_cache (project_id, cache_key, task_type, agent_id, evidence_hash, model_id, instruction_version, "
                        "output_schema_version, output, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, "
                        "CASE WHEN %s::interval IS NULL THEN NULL ELSE clock_timestamp() + %s::interval END) "
                        "ON CONFLICT (project_id, cache_key) DO UPDATE SET task_type = EXCLUDED.task_type, agent_id = EXCLUDED.agent_id, "
                        "evidence_hash = EXCLUDED.evidence_hash, model_id = EXCLUDED.model_id, instruction_version = EXCLUDED.instruction_version, "
                        "output_schema_version = EXCLUDED.output_schema_version, output = EXCLUDED.output, created_at = clock_timestamp(), "
                        "expires_at = EXCLUDED.expires_at, hit_count = 0 "
                        "WHERE result_cache.expires_at IS NOT NULL AND result_cache.expires_at <= clock_timestamp() RETURNING cache_key",
                        (pid, key, task_type, agent, evidence_hash, model_id, instruction_version, output_schema_version, Jsonb(output), ttl, ttl))
        return row is not None

    # ---- checkpoints --------------------------------------------------------------------------------------------
    def last_checkpoint(self, pid):
        return self._one("SELECT version, run_id, state, next_action FROM checkpoints WHERE project_id = %s ORDER BY version DESC LIMIT 1", (pid,))

    def add_checkpoint(self, h: RunHandle, state, next_action) -> int:
        version = self._one("SELECT coalesce(max(version), 0) + 1 AS v FROM checkpoints WHERE project_id = %s", (h.project_id,))["v"]
        try:
            self.conn.execute("INSERT INTO checkpoints (project_id, version, run_id, state, next_action, lease_epoch) VALUES (%s, %s, %s, %s, %s, %s)",
                              (h.project_id, version, h.run_id, Jsonb(state), Jsonb(next_action), h.epoch))
        except pg.ObjectNotInPrerequisiteState as e:
            raise StaleLease("checkpoint refused: stale or expired lease") from e
        return version

    # ---- reports ------------------------------------------------------------------------------------------------
    def create_report(self, pid, run, payload: SynthesisPayload, basis: str | None = None) -> UUID:
        """basis = fingerprint of the verified claims the report was built from (lets the pipeline skip unchanged inputs)."""
        rid = uuid4()
        self.conn.execute("INSERT INTO reports (project_id, report_id, run_id, status, content) VALUES (%s, %s, %s, 'draft', %s)",
                          (pid, rid, run, Jsonb({"synthesis": payload.model_dump(mode="json"), "markdown": render_markdown(payload), "basis": basis})))
        return rid

    def report(self, pid, report_id, lock=False):
        return self._one("SELECT run_id, status, content FROM reports WHERE project_id = %s AND report_id = %s"
                         + (" FOR UPDATE" if lock else ""), (pid, report_id))

    def citation_problems(self, pid, citations: Iterable[Citation]) -> list[dict]:
        """A citation is usable only if it points at the claim's CURRENT verification, that verdict is PASS, the cited
        evidence is part of that verification, and the paper is not retracted."""
        problems = []
        for c in dict.fromkeys(citations):
            latest = self._one("SELECT verification_id, verdict FROM verifications WHERE project_id = %s AND claim_id = %s "
                               "ORDER BY seq DESC LIMIT 1", (pid, c.claim_id))
            if latest is None:
                kind = "unverified"
            elif latest["verification_id"] != c.verification_id:
                kind = "stale"
            elif latest["verdict"] != "PASS":
                kind = "not_pass"
            elif self._one("SELECT 1 AS x FROM verification_evidence WHERE project_id = %s AND verification_id = %s AND evidence_id = %s",
                           (pid, c.verification_id, c.evidence_id)) is None:
                kind = "evidence_not_verified"
            elif self._one("SELECT 1 AS x FROM claims cl JOIN papers p ON p.project_id = cl.project_id AND p.paper_id = cl.paper_id "
                           "WHERE cl.project_id = %s AND cl.claim_id = %s AND p.retraction_status = 'retracted'", (pid, c.claim_id)):
                kind = "retracted"
            else:
                continue
            problems.append({"claim_id": c.claim_id, "verification_id": c.verification_id, "kind": kind})
        return problems

    def insert_citation(self, pid, report_id, c: Citation):
        self.conn.execute("INSERT INTO report_citations (project_id, report_id, claim_id, evidence_id, verification_id) VALUES (%s, %s, %s, %s, %s)",
                          (pid, report_id, c.claim_id, c.evidence_id, c.verification_id))

    def report_citations(self, pid, report_id) -> list[Citation]:
        rows = self.conn.execute("SELECT claim_id, verification_id, evidence_id FROM report_citations WHERE project_id = %s AND report_id = %s",
                                 (pid, report_id)).fetchall()
        return [Citation(**r) for r in rows]

    def set_report_status(self, pid, report_id, status):
        self.conn.execute("UPDATE reports SET status = %s WHERE project_id = %s AND report_id = %s", (status, pid, report_id))

    # ---- papers, evidence, claims, verifications (pipeline persistence; all idempotent) -------------------------------
    def insert_candidate(self, pid, c: Candidate, *, reject_reason: str | None = None) -> str:
        """'new' | 'known' (same paper id replayed) | 'duplicate' (an identifier already belongs to another paper).
        No accessible evidence (E0) -> needs_review, never counted against the quota and never analysed."""
        if self._one("SELECT 1 AS x FROM papers WHERE project_id = %s AND paper_id = %s", (pid, c.paper_id)):
            return "known"
        idents = [("source", f"{c.source}:{c.source_record_id}")] + ([("doi", normalize_doi(c.doi))] if c.doi else [])
        for ns, v in idents:
            if self._one("SELECT 1 AS x FROM paper_identifiers WHERE project_id = %s AND namespace = %s AND normalized_identifier = %s", (pid, ns, v)):
                return "duplicate"
        status = "rejected" if reject_reason else ("needs_review" if c.access_level == "E0" else "candidate")
        self.conn.execute("INSERT INTO papers (project_id, paper_id, title, publication_year, authors, publication_type, canonical_url, status, "
                          "relevance_reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (pid, c.paper_id, c.title, c.publication_year, c.authors, c.publication_type, str(c.canonical_url), status,
                           reject_reason or c.relevance_reason))
        for ns, v in idents:
            self.conn.execute("INSERT INTO paper_identifiers (project_id, paper_id, namespace, normalized_identifier) VALUES (%s, %s, %s, %s)", (pid, c.paper_id, ns, v))
        for e in c.evidence:
            self.conn.execute("INSERT INTO evidence (project_id, paper_id, evidence_id, access_level, source_url, locator, content, retrieved_at, content_hash) "
                              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                              (pid, c.paper_id, e.evidence_id, e.access_level, str(e.source_url), e.locator, e.content, e.retrieved_at, e.content_hash))
        return "new"

    def waiting_papers(self, pid) -> list[UUID]:
        return [r["paper_id"] for r in self.conn.execute("SELECT paper_id FROM papers WHERE project_id = %s AND status IN ('candidate', 'queued') "
                                                         "ORDER BY added_at, paper_id", (pid,)).fetchall()]

    def papers_to_analyze(self, pid) -> dict[UUID, list[str]]:
        """Accepted papers with stored evidence that have not been analysed -> their evidence hashes."""
        rows = self.conn.execute(
            "SELECT p.paper_id, array_agg(e.content_hash ORDER BY e.content_hash) AS hashes FROM papers p JOIN evidence e "
            "ON e.project_id = p.project_id AND e.paper_id = p.paper_id WHERE p.project_id = %s AND p.status = 'pending_evidence' "
            "AND p.retraction_status <> 'retracted' GROUP BY p.paper_id, p.accepted_at ORDER BY p.accepted_at, p.paper_id", (pid,)).fetchall()
        return {r["paper_id"]: r["hashes"] for r in rows}

    def paper_title(self, pid, paper_id) -> str:
        row = self._one("SELECT title FROM papers WHERE project_id = %s AND paper_id = %s", (pid, paper_id))
        if row is None:
            raise InvalidTask("unknown paper")
        return row["title"]

    def paper_evidence(self, pid, paper_id) -> list[Evidence]:
        rows = self.conn.execute("SELECT evidence_id, paper_id, access_level, source_url, locator, content, retrieved_at, content_hash FROM evidence "
                                 "WHERE project_id = %s AND paper_id = %s ORDER BY evidence_id", (pid, paper_id)).fetchall()
        return [Evidence(**r) for r in rows]

    def insert_analysis(self, pid, run, payload: AnalysisPayload):
        p = self._one("SELECT status FROM papers WHERE project_id = %s AND paper_id = %s FOR UPDATE", (pid, payload.paper_id))
        if p is None or p["status"] not in ("pending_evidence", "analyzed"):
            raise InvalidTask("paper is unknown or not awaiting analysis")
        for c in payload.claims:
            self.conn.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, claim_type, context, limitations, quote, uncertainty, "
                              "quantities, derivation) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                              (pid, c.paper_id, c.claim_id, c.statement, c.claim_kind, c.claim_type, Jsonb(c.context), c.limitations, c.quote, c.uncertainty,
                               Jsonb([q.model_dump(mode="json") for q in c.quantities]), c.derivation))
            for eid in c.evidence_ids:
                self.conn.execute("INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                                  (pid, c.paper_id, c.claim_id, eid))
        self.conn.execute("INSERT INTO paper_analyses (project_id, analysis_id, paper_id, run_id, depth, summary) VALUES (%s, %s, %s, %s, %s, %s)",
                          (pid, uuid5(TASK_NS, f"analysis|{run}|{payload.paper_id}"), payload.paper_id, run, payload.depth, payload.summary))
        self.conn.execute("UPDATE papers SET status = 'analyzed' WHERE project_id = %s AND paper_id = %s AND status = 'pending_evidence'", (pid, payload.paper_id))

    def claims_to_verify(self, pid) -> dict[UUID, list[UUID]]:
        """paper -> claims that have no verification yet (claims of retracted papers are excluded)."""
        rows = self.conn.execute(
            "SELECT c.paper_id, c.claim_id FROM claims c JOIN papers p ON p.project_id = c.project_id AND p.paper_id = c.paper_id "
            "WHERE c.project_id = %s AND p.retraction_status <> 'retracted' AND NOT EXISTS (SELECT 1 FROM verifications v "
            "WHERE v.project_id = c.project_id AND v.claim_id = c.claim_id) ORDER BY c.paper_id, c.claim_id", (pid,)).fetchall()
        out: dict[UUID, list[UUID]] = {}
        for r in rows:
            out.setdefault(r["paper_id"], []).append(r["claim_id"])
        return out

    def claims(self, pid, claim_ids: Iterable[UUID]) -> list[Claim]:
        out = []
        for cid in sorted(set(claim_ids)):
            c = self._one("SELECT paper_id, claim_id, statement, claim_kind, claim_type, context, limitations, quote, uncertainty, quantities, derivation "
                          "FROM claims WHERE project_id = %s AND claim_id = %s", (pid, cid))
            if c is None:
                raise InvalidTask("unknown claim")
            ev = [r["evidence_id"] for r in self.conn.execute("SELECT evidence_id FROM claim_evidence WHERE project_id = %s AND claim_id = %s "
                                                              "ORDER BY evidence_id", (pid, cid)).fetchall()]
            out.append(Claim(evidence_ids=ev, **c))
        return out

    def insert_verification(self, pid, run, v: Verification, *, model, instruction_version, evidence_snapshot) -> UUID:
        allowed = {r["evidence_id"] for r in self.conn.execute("SELECT evidence_id FROM claim_evidence WHERE project_id = %s AND claim_id = %s",
                                                               (pid, v.claim_id)).fetchall()}
        if not allowed:
            raise InvalidTask("verification of an unknown claim")
        if not set(v.evidence_ids) <= allowed:
            raise InvalidTask("verification cites evidence outside the claim")
        vid = uuid4()
        self.conn.execute("INSERT INTO verifications (project_id, verification_id, claim_id, run_id, verdict, rationale, verifier_model, "
                          "instruction_version, evidence_snapshot) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (pid, vid, v.claim_id, run, v.verdict.value, v.rationale, model, instruction_version, evidence_snapshot))
        for eid in v.evidence_ids:
            self.conn.execute("INSERT INTO verification_evidence (project_id, verification_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)",
                              (pid, vid, v.claim_id, eid))
        return vid

    def insert_relation(self, pid, run, rel, *, current: dict) -> UUID:
        """`current` maps claim_id -> its CURRENT PASS verification_id. A relation may only link such claims, and it records which
        verification of each it was computed from, so re-verification makes it stale."""
        if rel.left_claim_id not in current or rel.right_claim_id not in current:
            raise InvalidTask("relation links a claim that is not currently verified (PASS)")
        rid = uuid4()
        self.conn.execute("INSERT INTO claim_relations (project_id, relation_id, run_id, left_claim_id, right_claim_id, relation_type, rationale, "
                          "context_comparison, left_verification_id, right_verification_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (pid, rid, run, rel.left_claim_id, rel.right_claim_id, rel.relation_type, rel.rationale, Jsonb(rel.context_comparison),
                           current[rel.left_claim_id], current[rel.right_claim_id]))
        return rid

    def relations_split(self, pid) -> tuple[list[dict], list[dict]]:
        """(current, stale). Current = both claims still have the verification the relation was computed from, and it is still their latest PASS."""
        cur = {c["claim_id"]: c["verification_id"] for c in self.passed_claims(pid)}
        rows = self.conn.execute("SELECT relation_id, run_id, left_claim_id, right_claim_id, relation_type, rationale, context_comparison, "
                                 "left_verification_id, right_verification_id FROM claim_relations WHERE project_id = %s "
                                 "AND left_verification_id IS NOT NULL ORDER BY relation_id", (pid,)).fetchall()
        ok = [r for r in rows if cur.get(r["left_claim_id"]) == r["left_verification_id"] and cur.get(r["right_claim_id"]) == r["right_verification_id"]]
        return ok, [r for r in rows if r not in ok]

    def version_map(self, pid) -> dict:
        return {r["paper_id"]: r["version_of_paper_id"] for r in self.conn.execute(
            "SELECT paper_id, version_of_paper_id FROM papers WHERE project_id = %s AND version_of_paper_id IS NOT NULL", (pid,)).fetchall()}

    # ---- critic, debate, evaluation, optimization
    def critiqued_claims(self, pid) -> set:
        return {r["claim_id"] for r in self.conn.execute("SELECT DISTINCT claim_id FROM critiques WHERE project_id = %s", (pid,)).fetchall()}

    def insert_critique(self, pid, run, c, *, current: dict) -> UUID:
        if c.claim_id not in current:
            raise InvalidTask("critique of a claim that is not currently verified (PASS)")
        allowed = {r["evidence_id"] for r in self.conn.execute("SELECT evidence_id FROM claim_evidence WHERE project_id = %s AND claim_id = %s",
                                                               (pid, c.claim_id)).fetchall()}
        if not set(c.evidence_ids) <= allowed:
            raise InvalidTask("critique cites evidence outside the claim")
        cid = uuid4()
        self.conn.execute("INSERT INTO critiques (project_id, critique_id, claim_id, run_id, issue_type, severity, origin, rationale, uncertainty) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", (pid, cid, c.claim_id, run, c.issue_type, c.severity, c.origin, c.rationale, c.uncertainty))
        for e in c.evidence_ids:
            self.conn.execute("INSERT INTO critique_evidence (project_id, critique_id, evidence_id) VALUES (%s, %s, %s)", (pid, cid, e))
        return cid

    def decided_relations(self, pid) -> dict:
        return {r["relation_id"]: r for r in self.conn.execute("SELECT DISTINCT ON (relation_id) relation_id, outcome, rationale, dissent FROM decisions "
                                                               "WHERE project_id = %s AND relation_id IS NOT NULL ORDER BY relation_id, created_at DESC", (pid,)).fetchall()}

    def insert_debate(self, pid, run, relation_id, rounds, outcome, rationale, dissent) -> UUID:
        for round_no, agent_id, assessment in rounds:
            self.conn.execute("INSERT INTO debate_rounds (project_id, relation_id, round_no, agent_id, assessment) VALUES (%s, %s, %s, %s, %s)",
                              (pid, relation_id, round_no, agent_id, Jsonb(assessment)))
        did = uuid4()
        self.conn.execute("INSERT INTO decisions (project_id, decision_id, run_id, relation_id, outcome, rationale, dissent) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                          (pid, did, run, relation_id, outcome, rationale, Jsonb(dissent)))
        return did

    def insert_evaluation(self, pid, run, p) -> UUID:
        eid = uuid4()
        self.conn.execute("INSERT INTO evaluation_results (project_id, evaluation_id, run_id, mode, metrics, limitations) VALUES (%s, %s, %s, %s, %s, %s)",
                          (pid, eid, run, p.mode, Jsonb([m.model_dump(mode="json") for m in p.metrics]), list(p.limitations)))
        return eid

    def run_evaluation(self, pid, run):
        return self._one("SELECT evaluation_id FROM evaluation_results WHERE project_id = %s AND run_id = %s LIMIT 1", (pid, run))

    def insert_optimization(self, pid, eval_id, p) -> UUID:
        oid = uuid4()
        self.conn.execute("INSERT INTO optimization_proposals (project_id, proposal_id, evaluation_id, hypothesis, experiment, rollback_plan, status, "
                          "acceptance_criteria) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                          (pid, oid, eval_id, p.hypothesis, Jsonb({"experiment": p.experiment}), p.rollback_plan, p.status, list(p.acceptance_criteria)))
        return oid

    def passed_claims(self, pid) -> list[dict]:
        """Claims whose CURRENT (latest) verification is PASS, from non-retracted papers, with the evidence that verification covers."""
        rows = self.conn.execute(
            "SELECT c.claim_id, c.statement, c.paper_id, v.verification_id FROM claims c JOIN papers p ON p.project_id = c.project_id "
            "AND p.paper_id = c.paper_id JOIN LATERAL (SELECT x.verification_id, x.verdict FROM verifications x WHERE x.project_id = c.project_id "
            "AND x.claim_id = c.claim_id ORDER BY x.seq DESC LIMIT 1) v ON true WHERE c.project_id = %s AND v.verdict = 'PASS' "
            "AND p.retraction_status <> 'retracted' ORDER BY c.claim_id", (pid,)).fetchall()
        for r in rows:
            r["evidence_ids"] = [e["evidence_id"] for e in self.conn.execute(
                "SELECT evidence_id FROM verification_evidence WHERE project_id = %s AND verification_id = %s ORDER BY evidence_id",
                (pid, r["verification_id"])).fetchall()]
        return rows

    def coverage(self, pid) -> dict:
        papers = {r["status"]: r["n"] for r in self.conn.execute("SELECT status, count(*) AS n FROM papers WHERE project_id = %s GROUP BY status", (pid,))}
        verdicts = {r["verdict"]: r["n"] for r in self.conn.execute(
            "SELECT COALESCE((SELECT x.verdict FROM verifications x WHERE x.project_id = c.project_id AND x.claim_id = c.claim_id "
            "ORDER BY x.seq DESC LIMIT 1), 'UNVERIFIED') AS verdict, count(*) AS n FROM claims c WHERE c.project_id = %s GROUP BY 1", (pid,))}
        return {"papers": papers, "claims": verdicts}

    def latest_report(self, pid):
        return self._one("SELECT report_id, run_id, status, content, created_at FROM reports WHERE project_id = %s ORDER BY created_at DESC, report_id DESC LIMIT 1", (pid,))

    # ---- API: idempotency and read models
    def idem_get(self, user, key):
        return self._one("SELECT request_hash, response FROM api_idempotency WHERE user_id = %s AND idem_key = %s", (user, key))

    def idem_put(self, user, key, request_hash, response) -> None:
        self.conn.execute("INSERT INTO api_idempotency (user_id, idem_key, request_hash, response) VALUES (%s, %s, %s, %s)", (user, key, request_hash, Jsonb(response)))

    # ---- dashboard read models (owner-checked by the controller; nothing here writes)
    def list_projects(self, owner):
        return self.conn.execute("SELECT project_id, title, status, active_plan_version, created_at FROM projects WHERE owner_id = %s "
                                 "ORDER BY created_at DESC, project_id LIMIT 200", (owner,)).fetchall()

    def plan_versions(self, pid):
        return self.conn.execute(
            "SELECT p.version, p.question, p.scope, p.approved_sources, p.allow_preprints, p.target_papers, p.daily_cap, p.max_search_attempts, p.max_debate_rounds, "
            "p.budget_microusd, p.timezone, p.report_language, p.stopping_criteria, p.approved_by, p.approved_at, "
            "CASE WHEN p.approved_at IS NOT NULL THEN 'approved' WHEN EXISTS (SELECT 1 FROM approval_events e WHERE e.project_id = p.project_id "
            "AND e.plan_version = p.version AND e.approved = false) THEN 'rejected' ELSE 'pending' END AS state "
            "FROM plan_versions p WHERE p.project_id = %s ORDER BY p.version", (pid,)).fetchall()

    def runs(self, pid, limit=50):
        return self.conn.execute("SELECT run_id, plan_version, status, trigger_kind, triggered_at, completed_at FROM runs WHERE project_id = %s "
                                 "ORDER BY triggered_at DESC, run_id LIMIT %s", (pid, limit)).fetchall()

    def activity(self, pid, limit=200):
        by_agent: dict = {}
        for r in self.conn.execute("SELECT agent_id, status, count(*) AS n FROM tasks WHERE project_id = %s GROUP BY 1, 2", (pid,)):
            by_agent.setdefault(r["agent_id"], {})[r["status"]] = r["n"]
        rows = self.conn.execute(
            "SELECT t.run_id, t.task_id, t.agent_id AS agent, t.task_type, t.status, t.retry_count, t.max_retries, COALESCE(u.model_id, t.input_snapshot->>'model_id') AS model_id, (t.input_snapshot->>'model_id') IS NOT NULL AS model_call, u.input_tokens, u.output_tokens, "
            "u.latency_ms, u.actual_microusd, u.state AS usage_state FROM tasks t JOIN runs r ON r.project_id = t.project_id AND r.run_id = t.run_id "
            "LEFT JOIN usage_events u ON u.project_id = t.project_id AND u.task_id = t.task_id AND u.run_id = t.run_id WHERE t.project_id = %s "
            "ORDER BY r.triggered_at DESC, t.run_id, array_position(ARRAY['research','analysis','verification','redundancy','contradiction','critic','synthesis',"
            "'evaluation','optimization','orchestrator'], t.agent_id), t.task_id LIMIT %s", (pid, limit + 1)).fetchall()
        return by_agent, rows[:limit], len(rows) > limit

    def claim_detail(self, pid, claim_id):
        c = self._one("SELECT c.claim_id, c.statement, c.claim_kind, c.claim_type, c.quote, c.context, c.limitations, c.uncertainty, c.paper_id FROM claims c "
                      "WHERE c.project_id = %s AND c.claim_id = %s", (pid, claim_id))
        if c is None:
            return None
        c["paper"] = self._one("SELECT paper_id, title, canonical_url AS url, publication_year, publication_type FROM papers WHERE project_id = %s AND paper_id = %s", (pid, c.pop("paper_id")))
        c["evidence"] = self.conn.execute("SELECT e.evidence_id, e.locator, e.access_level, e.source_url, e.content FROM evidence e JOIN claim_evidence ce "
                                          "ON ce.project_id = e.project_id AND ce.evidence_id = e.evidence_id WHERE ce.project_id = %s AND ce.claim_id = %s "
                                          "ORDER BY e.evidence_id", (pid, claim_id)).fetchall()
        c["verification"] = self._one("SELECT verification_id, verdict, rationale, verifier_model FROM verifications WHERE project_id = %s AND claim_id = %s "
                                      "ORDER BY seq DESC LIMIT 1", (pid, claim_id))
        return c

    def run_summary(self, pid, run_id):
        return self._one("SELECT run_id, plan_version, status, trigger_kind, triggered_at, completed_at FROM runs WHERE project_id = %s AND run_id = %s", (pid, run_id))

    def operational_metrics(self, pid) -> dict:
        q = lambda sql: self.conn.execute(sql, (pid,)).fetchall()
        usage = self._one("SELECT count(*) AS provider_calls, COALESCE(sum(input_tokens), 0)::bigint AS input_tokens, COALESCE(sum(output_tokens), 0)::bigint AS output_tokens, "
                          "COALESCE(sum(actual_microusd), 0)::bigint AS actual_microusd, COALESCE(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::bigint AS median_latency_ms "
                          "FROM usage_events WHERE project_id = %s AND state IN ('settled', 'uncertain')", (pid,))
        return {
            "runs": {r["status"]: r["n"] for r in q("SELECT status, count(*) AS n FROM runs WHERE project_id = %s GROUP BY status")},
            "tasks": {f"{r['agent_id']}:{r['status']}": r["n"] for r in q("SELECT agent_id, status, count(*) AS n FROM tasks WHERE project_id = %s GROUP BY 1, 2 ORDER BY 1, 2")},
            "usage": {**usage, "models": sorted(x["m"] for x in q(
                "SELECT DISTINCT COALESCE(u.model_id, t.input_snapshot->>'model_id') AS m FROM usage_events u JOIN tasks t ON t.project_id = u.project_id "
                "AND t.run_id = u.run_id AND t.task_id = u.task_id WHERE u.project_id = %s AND u.state IN ('settled', 'uncertain') "
                "AND COALESCE(u.model_id, t.input_snapshot->>'model_id') IS NOT NULL"))},
            "decisions": {r["outcome"]: r["n"] for r in q("SELECT outcome, count(*) AS n FROM decisions WHERE project_id = %s GROUP BY 1")},
            "critiques": self._one("SELECT count(*) AS n FROM critiques WHERE project_id = %s", (pid,))["n"],
            "pending_optimization_proposals": self._one("SELECT count(*) AS n FROM optimization_proposals WHERE project_id = %s AND status = 'awaiting_approval'", (pid,))["n"],
            "latest_evaluation": self._one("SELECT mode, metrics, limitations FROM evaluation_results WHERE project_id = %s ORDER BY run_id DESC LIMIT 1", (pid,)),
        }

    def task_counts(self, pid, run) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self.conn.execute("SELECT status, count(*) AS n FROM tasks WHERE project_id = %s AND run_id = %s GROUP BY status", (pid, run))}
