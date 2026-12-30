"""Stage 3: controller + repository. Each test seeds its own committed project (unique IDs) in the shared test database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import psycopg
import pytest
from psycopg import errors as E
from backend.researchmind import settings
from backend.researchmind.contracts import Agent, Citation, HelpRequest, Plan, Ref, Result, SynthesisPayload, TaskState, Usage
from backend.researchmind.controller import Controller, Principal, TaskSpec
from backend.researchmind.errors import (BudgetExceeded, InvalidState, InvalidTask, ReportValidationError, StaleLease, Unauthorized)
from backend.researchmind.repository import Repository, cache_key, combined_evidence_hash, connect
from .helpers import new_claim, new_evidence, new_paper, new_project, new_verification

pytestmark = pytest.mark.db
OWNER = Principal("owner")
OPTS = " options='-c search_path=researchmind,public'"
PLAN = dict(question="Q", scope="S", approved_sources=["fixture"], allow_preprints=True, target_papers=10, daily_cap=5,
            max_search_attempts=3, max_debate_rounds=2, budget_microusd=1_000_000, timezone="Asia/Jerusalem",
            report_language="en", stopping_criteria=["C"])
PAYLOADS = {Agent.RESEARCH: {"kind": "research", "candidates": [], "attempts": 1, "warnings": []},
            Agent.VERIFICATION: {"kind": "verification", "verifications": []},
            Agent.ANALYSIS: {"kind": "analysis", "paper_id": uuid4(), "depth": "L1", "summary": "s", "claims": []}}


# ---------------------------------------------------------------- helpers
@pytest.fixture
def dsn(test_db):
    return settings.dsn(test_db)


@pytest.fixture
def ctl(dsn):
    return Controller(dsn)


def q(dsn, query, params=()):
    with connect(dsn) as c:
        cur = c.execute(query, params)
        return cur.fetchall() if cur.description else None


def seed(dsn, **kw):
    with psycopg.connect(dsn + OPTS) as c:
        return new_project(c, **kw)


def start(ctl, pid, key=None, worker="w1"):
    res = ctl.start_run(OWNER, pid, key or str(uuid4()), worker_id=worker)
    assert res.handle is not None, res.status
    return res.handle


def spec(**kw):
    base = dict(agent=Agent.RESEARCH, task_type="search", objective=str(uuid4()), scope="s", evidence_snapshot="snap",
                estimated_microusd=100, deadline=datetime.now(timezone.utc) + timedelta(hours=1),
                approved_sources=["fixture"], allowed_tools=["search"])
    return TaskSpec(**(base | kw))


def result_for(task, status="SUCCESS", usage=None):
    kw = dict(project_id=task.project_id, run_id=task.run_id, task_id=task.task_id, agent_id=task.agent_id, plan_version=task.plan_version,
              sop_version=task.sop_version, instruction_version=task.instruction_version, status=status, usage=usage)
    if status == "SUCCESS":
        kw["payload"] = PAYLOADS[task.agent_id]
    if status.endswith("ERROR"):
        kw["error"] = {"code": "x", "summary": "y"}
    return Result(**kw)


def claim_one(ctl, h):
    got = ctl.claim_tasks(h)
    assert len(got.tasks) == 1
    return got.tasks[0]


def expire_lease(dsn, run_id):
    q(dsn, "UPDATE runs SET lease_until = clock_timestamp() - interval '1 second' WHERE run_id = %s", (run_id,))


def budget(dsn, pid):
    return q(dsn, "SELECT * FROM budget_accounts WHERE project_id = %s", (pid,))[0]


def task_status(dsn, task_id):
    return q(dsn, "SELECT status, retry_count FROM tasks WHERE task_id = %s", (task_id,))[0]


# ---------------------------------------------------------------- authorization gates
def test_approval_path_ownership_and_no_implicit_consent(ctl, dsn):
    pid = ctl.create_project(OWNER, "p", Plan(**PLAN))
    with pytest.raises(InvalidState):
        ctl.start_run(OWNER, pid, "k", worker_id="w1")                       # awaiting approval: nothing runs
    with pytest.raises(Unauthorized):
        ctl.approve_plan(Principal("mallory"), pid, 1, approve=True)
    with pytest.raises(Unauthorized):
        ctl.approve_plan(OWNER, uuid4(), 1, approve=True)                    # unknown project is indistinguishable
    ctl.approve_plan(OWNER, pid, 1, approve=True)
    assert q(dsn, "SELECT status FROM projects WHERE project_id = %s", (pid,))[0]["status"] == "ACTIVE"
    assert budget(dsn, pid)["ceiling_microusd"] == 1_000_000
    assert q(dsn, "SELECT approved FROM approval_events WHERE project_id = %s", (pid,)) == [{"approved": True}]
    with pytest.raises(Unauthorized):
        ctl.start_run(Principal("mallory"), pid, "k", worker_id="w1")
    assert ctl.start_run(OWNER, pid, "k", worker_id="w1").status == "started"


def test_new_plan_version_has_no_effect_until_approved(ctl, dsn):
    pid = seed(dsn)
    v2 = ctl.propose_plan_version(OWNER, pid, Plan(**PLAN | {"budget_microusd": 9_000_000}))
    assert q(dsn, "SELECT active_plan_version FROM projects WHERE project_id = %s", (pid,))[0]["active_plan_version"] == 1
    assert budget(dsn, pid)["ceiling_microusd"] == 1_000_000
    ctl.approve_plan(OWNER, pid, v2, approve=False)                          # a refusal is recorded and changes nothing
    assert budget(dsn, pid)["ceiling_microusd"] == 1_000_000
    v3 = ctl.propose_plan_version(OWNER, pid, Plan(**PLAN | {"budget_microusd": 9_000_000}))
    ctl.approve_plan(OWNER, pid, v3, approve=True)
    assert budget(dsn, pid)["ceiling_microusd"] == 9_000_000


@pytest.mark.parametrize("override, exc", [
    (dict(approved_sources=["pubmed"]), Unauthorized),                        # source not in the approved plan
    (dict(allowed_tools=["shell"]), Unauthorized),                            # tool unknown to every role
    (dict(allowed_tools=["read_evidence"]), Unauthorized),                    # another role's tool
    (dict(input_refs=[Ref(kind="paper", id=uuid4())]), Unauthorized),         # reference that does not exist
    (dict(estimated_microusd=10 ** 9), BudgetExceeded),
    (dict(deadline=datetime.now(timezone.utc) - timedelta(seconds=1)), InvalidTask),
    (dict(parent_task_id=uuid4()), InvalidTask),
])
def test_unauthorized_or_invalid_tasks_are_rejected_and_nothing_is_queued(ctl, dsn, override, exc):
    pid = seed(dsn)
    h = start(ctl, pid)
    with pytest.raises(exc):
        ctl.enqueue_task(h, spec(**override))
    assert q(dsn, "SELECT count(*) AS n FROM tasks WHERE project_id = %s", (pid,))[0]["n"] == 0


def test_cross_project_reference_and_foreign_task_are_rejected(ctl, dsn):
    a, b = seed(dsn), seed(dsn)
    with psycopg.connect(dsn + OPTS) as c:
        foreign_paper = new_paper(c, b)
    ha, hb = start(ctl, a), start(ctl, b)
    with pytest.raises(Unauthorized):
        ctl.enqueue_task(ha, spec(input_refs=[Ref(kind="paper", id=foreign_paper)]))
    ctl.enqueue_task(hb, spec())
    foreign_task = claim_one(ctl, hb)
    with pytest.raises(Unauthorized):                                         # B's task presented under A's lease
        ctl.complete_task(ha, foreign_task, result_for(foreign_task))


def test_help_requests_are_proposals_that_can_be_rejected(ctl, dsn):
    h = start(ctl, seed(dsn, concurrency=3))
    ctl.enqueue_task(h, spec(agent=Agent.CONTRADICTION, task_type="compare", allowed_tools=["read_evidence"]))
    parent = claim_one(ctl, h)
    req = dict(target_agent=Agent.CRITIC, task_type="critique", input_refs=[], reason="needs critique", priority="normal",
               estimated_microusd=100, parent_task_id=parent.task_id, remaining_rounds=1)
    ctl.submit_help_request(h, parent, HelpRequest(**req))
    with pytest.raises(InvalidTask, match="duplicate"):
        ctl.submit_help_request(h, parent, HelpRequest(**req))
    with pytest.raises(Unauthorized):                                         # role may not ask for the orchestrator
        ctl.submit_help_request(h, parent, HelpRequest(**req | {"target_agent": Agent.ORCHESTRATOR}))
    with pytest.raises(BudgetExceeded):
        ctl.submit_help_request(h, parent, HelpRequest(**req | {"reason": "other", "estimated_microusd": 10 ** 9}))
    with pytest.raises(Unauthorized):                                         # request made on behalf of a different task
        ctl.submit_help_request(h, parent, HelpRequest(**req | {"parent_task_id": uuid4()}))
    critic = next(t for t in ctl.claim_tasks(h).tasks if t.agent_id is Agent.CRITIC)
    back = HelpRequest(**req | {"target_agent": Agent.CONTRADICTION, "task_type": "compare", "parent_task_id": critic.task_id})
    with pytest.raises(InvalidTask, match="cycle"):                           # critic asking for the task that asked it
        ctl.submit_help_request(h, critic, back)


# ---------------------------------------------------------------- idempotency, leases, stale workers
def test_repeated_and_overlapping_triggers_create_one_run(ctl, dsn):
    pid = seed(dsn)
    a = ctl.start_run(OWNER, pid, "k1", worker_id="w1")
    assert (a.status, a.handle.epoch) == ("started", 1)
    dup = ctl.start_run(OWNER, pid, "k1", worker_id="w2")
    assert (dup.status, dup.run_id, dup.handle) == ("duplicate_in_progress", a.run_id, None)
    assert ctl.start_run(OWNER, pid, "k2", worker_id="w2").status == "busy"
    ctl.commit_run(a.handle, "committed", {"n": 1}, {"next": "x"})
    assert ctl.start_run(OWNER, pid, "k1", worker_id="w3").status == "duplicate_completed"
    assert ctl.start_run(OWNER, pid, "k2", worker_id="w3").status == "started"
    assert q(dsn, "SELECT count(*) AS n FROM runs WHERE project_id = %s", (pid,))[0]["n"] == 2


def test_enqueue_is_idempotent(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    s = spec()
    (t1, c1), (t2, c2) = ctl.enqueue_task(h, s), ctl.enqueue_task(h, s)
    assert (t1 == t2, c1, c2) == (True, True, False)
    assert q(dsn, "SELECT count(*) AS n FROM tasks WHERE project_id = %s", (pid,))[0]["n"] == 1


def test_expired_lease_is_taken_over_inflight_work_reconciled_and_stale_worker_refused(ctl, dsn):
    pid = seed(dsn)
    h1 = start(ctl, pid, worker="w1")
    tid, _ = ctl.enqueue_task(h1, spec())
    task = claim_one(ctl, h1)
    assert budget(dsn, pid)["reserved_microusd"] == 100
    expire_lease(dsn, h1.run_id)                                              # w1 crashed
    s2 = ctl.start_run(OWNER, pid, "another-trigger", worker_id="w2")
    assert (s2.status, s2.run_id, s2.handle.epoch) == ("resumed", h1.run_id, 2)
    assert task_status(dsn, tid) == {"status": "queued", "retry_count": 1}    # requeued, one retry consumed
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["reconciliation_required"]) == (100, True)  # possible charge kept, never forgotten
    old_usage = q(dsn, "SELECT usage_id, state FROM usage_events WHERE project_id = %s", (pid,))[0]
    assert old_usage["state"] == "uncertain"
    for call in (lambda: ctl.claim_tasks(h1), lambda: ctl.complete_task(h1, task, result_for(task)),
                 lambda: ctl.commit_run(h1, "failed", {}, {}), lambda: ctl.heartbeat(h1), lambda: ctl.enqueue_task(h1, spec()),
                 lambda: ctl.add_dependency(h1, tid, tid), lambda: ctl.accept_paper(h1, uuid4()),
                 lambda: ctl.cache_put(h1, "a" * 64, task_type="t", agent="research", evidence_hash="e", model_id=None,
                                       instruction_version="1", output_schema_version="1.0", output={})):
        with pytest.raises(StaleLease):
            call()
    assert q(dsn, "SELECT count(*) AS n FROM checkpoints WHERE project_id = %s", (pid,))[0]["n"] == 0
    assert ctl.claim_tasks(s2.handle).blocked_for_reconciliation is True      # paid dispatch waits for the uncertain charge
    assert ctl.reconcile_usage(OWNER, pid, old_usage["usage_id"], no_charge=True) == "released"
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["reconciliation_required"]) == (0, False)
    retry = claim_one(ctl, s2.handle)                                         # resolved: the new holder carries on
    assert retry.retry_count == 1
    ctl.complete_task(s2.handle, retry, result_for(retry), usage=Usage(actual_microusd=40))
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"]) == (0, 40)


def test_exhausted_retries_fail_the_task_after_the_lease_is_lost_repeatedly(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid, worker="w0")
    tid, _ = ctl.enqueue_task(h, spec())
    for n in range(1, 4):                                                     # max_task_retries defaults to 2
        if task_status(dsn, tid)["status"] == "queued":
            claim_one(ctl, h)
        expire_lease(dsn, h.run_id)
        h = ctl.start_run(OWNER, pid, f"t{n}", worker_id=f"w{n}").handle
        for u in q(dsn, "SELECT usage_id FROM usage_events WHERE project_id = %s AND state = 'uncertain'", (pid,)):
            ctl.reconcile_usage(OWNER, pid, u["usage_id"], no_charge=True)     # paid dispatch is withheld until resolved
    assert task_status(dsn, tid) == {"status": "failed", "retry_count": 2}


# ---------------------------------------------------------------- task scheduling and dependencies
def test_dependencies_gate_execution_and_cycles_are_rejected(ctl, dsn):
    h = start(ctl, seed(dsn, concurrency=3))
    a, _ = ctl.enqueue_task(h, spec())
    b, _ = ctl.enqueue_task(h, spec(), depends_on=[a])
    c, _ = ctl.enqueue_task(h, spec(), depends_on=[b])
    for expected in (a, b, c):                                                # strictly sequential despite free slots
        task = claim_one(ctl, h)
        assert task.task_id == expected
        ctl.complete_task(h, task, result_for(task))
    with pytest.raises(InvalidTask, match="cycle"):
        ctl.add_dependency(h, a, c)
    with pytest.raises(InvalidTask, match="cycle"):
        ctl.add_dependency(h, a, a)
    with pytest.raises(InvalidTask):
        ctl.add_dependency(h, a, uuid4())


def test_concurrency_limit_from_the_plan(ctl, dsn):
    h = start(ctl, seed(dsn, concurrency=2))
    for _ in range(3):
        ctl.enqueue_task(h, spec())
    first = ctl.claim_tasks(h).tasks
    assert len(first) == 2 and ctl.claim_tasks(h).tasks == []
    ctl.complete_task(h, first[0], result_for(first[0]))
    assert len(ctl.claim_tasks(h).tasks) == 1


def test_failure_skips_dependents_and_review_blocks_commit(ctl, dsn):
    pid = seed(dsn, concurrency=3)
    h = start(ctl, pid)
    a, _ = ctl.enqueue_task(h, spec())
    b, _ = ctl.enqueue_task(h, spec(), depends_on=[a])
    c, _ = ctl.enqueue_task(h, spec(), depends_on=[b])
    ta = claim_one(ctl, h)
    assert ctl.complete_task(h, ta, result_for(ta, "FATAL_ERROR")) is TaskState.FAILED
    assert [task_status(dsn, x)["status"] for x in (b, c)] == ["skipped", "skipped"]
    ctl.commit_run(h, "committed", {}, {})                                    # nothing left open
    h2 = start(ctl, pid)
    a2, _ = ctl.enqueue_task(h2, spec())
    b2, _ = ctl.enqueue_task(h2, spec(), depends_on=[a2])
    t = claim_one(ctl, h2)
    assert ctl.complete_task(h2, t, result_for(t, "INSUFFICIENT_EVIDENCE")) is TaskState.NEEDS_REVIEW
    assert ctl.claim_tasks(h2).tasks == [] and task_status(dsn, b2)["status"] == "queued"   # waits for a human
    with pytest.raises(InvalidState):
        ctl.commit_run(h2, "committed", {}, {})
    ctl.commit_run(h2, "partial", {}, {})


def test_retryable_error_requeues_with_a_new_reservation_until_retries_are_spent(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    tid, _ = ctl.enqueue_task(h, spec())
    states = []
    for _ in range(3):
        t = claim_one(ctl, h)
        states.append(ctl.complete_task(h, t, result_for(t, "RETRYABLE_ERROR")))
    assert states == [TaskState.QUEUED, TaskState.QUEUED, TaskState.FAILED]
    assert q(dsn, "SELECT count(*) AS n FROM usage_events WHERE project_id = %s AND state = 'released'", (pid,))[0]["n"] == 3
    assert budget(dsn, pid)["reserved_microusd"] == 0                         # no provider call -> every hold released


# ---------------------------------------------------------------- budget
def _reservation_target(ctl, dsn, ceiling):
    pid = seed(dsn, budget=ceiling)
    h = start(ctl, pid)
    tid, _ = ctl.enqueue_task(h, spec(estimated_microusd=1))
    return pid, h, tid


def test_concurrent_reservations_never_exceed_the_ceiling(ctl, dsn):
    pid, h, tid = _reservation_target(ctl, dsn, 1000)

    def worker(i):
        conn = connect(dsn)
        try:
            with conn.transaction():
                Repository(conn).reserve(pid, h.run_id, tid, f"call-{i}", 100, "mock")
            return "ok"
        except BudgetExceeded:
            return "rejected"
        finally:
            conn.close()

    with ThreadPoolExecutor(20) as ex:
        out = list(ex.map(worker, range(20)))
    assert (out.count("ok"), out.count("rejected")) == (10, 10)
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["ceiling_microusd"]) == (1000, 1000)
    assert q(dsn, "SELECT count(*) AS n FROM usage_events WHERE project_id = %s", (pid,))[0]["n"] == 10   # rejected ones left no row


def test_same_provider_call_key_reserves_once_even_concurrently(ctl, dsn):
    pid, h, tid = _reservation_target(ctl, dsn, 10_000)

    def worker(_):
        conn = connect(dsn)
        try:
            with conn.transaction():
                return Repository(conn).reserve(pid, h.run_id, tid, "same-call", 100, "mock")[1]
        finally:
            conn.close()

    with ThreadPoolExecutor(8) as ex:
        created = list(ex.map(worker, range(8)))
    assert created.count(True) == 1 and budget(dsn, pid)["reserved_microusd"] == 100


def test_budget_exhaustion_pauses_the_project_without_overspending(ctl, dsn):
    pid = seed(dsn, budget=250, concurrency=3)
    h = start(ctl, pid)
    for _ in range(3):
        ctl.enqueue_task(h, spec())
    got = ctl.claim_tasks(h)
    assert len(got.tasks) == 2 and got.paused_for_budget
    assert q(dsn, "SELECT status FROM projects WHERE project_id = %s", (pid,))[0]["status"] == "PAUSED_BUDGET"
    assert budget(dsn, pid)["reserved_microusd"] == 200
    assert q(dsn, "SELECT count(*) AS n FROM tasks WHERE project_id = %s AND status = 'queued'", (pid,))[0]["n"] == 1
    assert ctl.claim_tasks(h).tasks == []
    with pytest.raises(InvalidState):
        ctl.enqueue_task(h, spec())


def test_known_actual_cost_is_preserved_when_it_exceeds_the_ceiling(ctl, dsn):
    """Regression: spend above the ceiling used to be flagged 'uncertain' with its amount thrown away."""
    pid = seed(dsn, budget=1000)
    h = start(ctl, pid)
    ctl.enqueue_task(h, spec(estimated_microusd=600))
    task = claim_one(ctl, h)
    ctl.complete_task(h, task, result_for(task), usage=Usage(actual_microusd=1500, input_tokens=10, output_tokens=5, latency_ms=7))
    ev = q(dsn, "SELECT * FROM usage_events WHERE project_id = %s", (pid,))[0]
    assert (ev["state"], ev["actual_microusd"], ev["input_tokens"], ev["output_tokens"], ev["latency_ms"]) == ("uncertain", 1500, 10, 5, 7)
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"], b["reconciliation_required"]) == (600, 0, True)
    with pytest.raises(InvalidState):                                          # releasing would erase a real charge
        ctl.reconcile_usage(OWNER, pid, ev["usage_id"], no_charge=True)
    v2 = ctl.propose_plan_version(OWNER, pid, Plan(**PLAN | {"budget_microusd": 5000}))
    ctl.approve_plan(OWNER, pid, v2, approve=True)                             # human raises the ceiling
    assert ctl.reconcile_usage(OWNER, pid, ev["usage_id"]) == "settled"        # books the PRESERVED amount
    ev = q(dsn, "SELECT state, actual_microusd FROM usage_events WHERE project_id = %s", (pid,))[0]
    b = budget(dsn, pid)
    assert ev == {"state": "settled", "actual_microusd": 1500}
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"], b["reconciliation_required"]) == (0, 1500, False)


def test_unknown_cost_stays_unknown_until_a_real_amount_is_supplied(ctl, dsn):
    pid = seed(dsn, budget=1000)
    h = start(ctl, pid)
    ctl.enqueue_task(h, spec(estimated_microusd=100))
    task = claim_one(ctl, h)
    ctl.complete_task(h, task, result_for(task), usage=Usage(input_tokens=3))   # provider call happened, cost not reported
    ev = q(dsn, "SELECT usage_id, state, actual_microusd, input_tokens FROM usage_events WHERE project_id = %s", (pid,))[0]
    assert (ev["state"], ev["actual_microusd"], ev["input_tokens"]) == ("uncertain", None, 3)   # not $0, tokens kept
    assert budget(dsn, pid)["reserved_microusd"] == 100
    with pytest.raises(InvalidTask):
        ctl.reconcile_usage(OWNER, pid, ev["usage_id"])
    assert ctl.reconcile_usage(OWNER, pid, ev["usage_id"], actual_microusd=30) == "settled"
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 30


# ---------------------------------------------------------------- interrupted transactions
def test_interrupted_completion_leaves_task_and_reservation_untouched(ctl, dsn, monkeypatch):
    pid = seed(dsn)
    h = start(ctl, pid)
    tid, _ = ctl.enqueue_task(h, spec())
    task = claim_one(ctl, h)

    def crash(*a, **k):
        raise RuntimeError("process died")
    monkeypatch.setattr(Repository, "finish_task", crash)
    with pytest.raises(RuntimeError):
        ctl.complete_task(h, task, result_for(task), usage=Usage(actual_microusd=40))
    monkeypatch.undo()
    assert task_status(dsn, tid)["status"] == "running"
    assert q(dsn, "SELECT state FROM usage_events WHERE project_id = %s", (pid,))[0]["state"] == "reserved"   # settlement rolled back too
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 0
    ctl.complete_task(h, task, result_for(task), usage=Usage(actual_microusd=40))
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 40


def test_interrupted_claim_does_not_strand_tasks_in_running(ctl, dsn, monkeypatch):
    pid = seed(dsn)
    h = start(ctl, pid)
    tid, _ = ctl.enqueue_task(h, spec())
    monkeypatch.setattr(Repository, "reserve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("died mid-claim")))
    with pytest.raises(RuntimeError):
        ctl.claim_tasks(h)
    monkeypatch.undo()
    assert task_status(dsn, tid)["status"] == "queued"
    assert len(ctl.claim_tasks(h).tasks) == 1


def test_mismatched_result_is_rejected_without_side_effects(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    tid, _ = ctl.enqueue_task(h, spec())
    task = claim_one(ctl, h)
    bad = result_for(task).model_copy(update={"task_id": uuid4()})
    with pytest.raises(InvalidTask):
        ctl.complete_task(h, task, bad)
    assert task_status(dsn, tid)["status"] == "running"


def test_commit_run_is_atomic_and_checkpoints_continue_across_runs(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    ctl.enqueue_task(h, spec())
    with pytest.raises(InvalidState):
        ctl.commit_run(h, "committed", {}, {})
    with pytest.raises(E.CheckViolation):                                      # fails AFTER the checkpoint insert: all rolled back
        ctl.commit_run(h, "bogus", {"x": 1}, {})
    assert q(dsn, "SELECT count(*) AS n FROM checkpoints WHERE project_id = %s", (pid,))[0]["n"] == 0
    assert q(dsn, "SELECT status FROM runs WHERE run_id = %s", (h.run_id,))[0]["status"] == "running"
    assert ctl.commit_run(h, "partial", {"step": 1}, {"next": "verify"}) == 1
    h2 = start(ctl, pid)
    assert ctl.last_checkpoint(OWNER, pid)["state"] == {"step": 1}
    assert ctl.claim_tasks(h2).tasks == []                                     # tasks are run-scoped: a new run starts with an empty queue
    ctl.enqueue_task(h2, spec())
    claimed = ctl.claim_tasks(h2).tasks
    assert len(claimed) == 1 and claimed[0].checkpoint_version == 1            # and sees the previous run's checkpoint
    ctl.complete_task(h2, claimed[0], result_for(claimed[0]))
    assert ctl.commit_run(h2, "committed", {"step": 2}, {}) == 2


# ---------------------------------------------------------------- quota
def _candidates(dsn, pid, n):
    with psycopg.connect(dsn + OPTS) as c:
        return [new_paper(c, pid, status="candidate") for _ in range(n)]


def _accept(dsn, pid, plan, paper):
    conn = connect(dsn)
    try:
        with conn.transaction():
            return Repository(conn).accept_paper(pid, paper, plan)
    finally:
        conn.close()


def _plan(dsn, pid):
    with connect(dsn) as c:
        return Repository(c).plan(pid, 1)


def test_concurrent_acceptance_cannot_exceed_the_daily_cap(dsn):
    pid = seed(dsn, daily=5, target=20)
    papers, plan = _candidates(dsn, pid, 12), _plan(dsn, pid)
    with ThreadPoolExecutor(12) as ex:
        out = list(ex.map(lambda p: _accept(dsn, pid, plan, p), papers))
    assert (out.count("accepted"), out.count("queued")) == (5, 7)
    assert q(dsn, "SELECT count(*) AS n FROM papers WHERE project_id = %s AND accepted_at IS NOT NULL", (pid,))[0]["n"] == 5


def test_cumulative_target_daily_rollover_and_version_collapse(dsn):
    pid = seed(dsn, daily=5, target=3)                                         # target binds before the daily cap
    plan = _plan(dsn, pid)
    out = [_accept(dsn, pid, plan, p) for p in _candidates(dsn, pid, 5)]
    assert out == ["accepted"] * 3 + ["queued"] * 2

    pid = seed(dsn, daily=2, target=20)                                        # a new local day frees the daily cap
    plan = _plan(dsn, pid)
    papers = _candidates(dsn, pid, 3)
    assert [_accept(dsn, pid, plan, p) for p in papers] == ["accepted", "accepted", "queued"]
    q(dsn, "UPDATE papers SET accepted_at = accepted_at - interval '1 day' WHERE project_id = %s AND accepted_at IS NOT NULL", (pid,))
    assert _accept(dsn, pid, plan, papers[2]) == "accepted"                    # the queued one is promoted

    pid = seed(dsn, daily=1, target=20)                                        # preprint + journal version = one study
    plan = _plan(dsn, pid)
    a, b, other = _candidates(dsn, pid, 3)
    q(dsn, "UPDATE papers SET version_of_paper_id = %s WHERE paper_id = %s", (a, b))
    assert [_accept(dsn, pid, plan, p) for p in (a, b, other)] == ["accepted", "accepted", "queued"]


# ---------------------------------------------------------------- cache
CACHE = dict(task_type="verify", agent="verification", model_id="m1", instruction_version="1", output_schema_version="1.0")


def _key(**kw):
    return cache_key(**(CACHE | dict(evidence_hash=combined_evidence_hash(["a" * 64, "b" * 64])) | kw))


def test_cache_hit_miss_isolation_and_key_sensitivity(ctl, dsn):
    pid, other = seed(dsn), seed(dsn)
    h = start(ctl, pid)
    key = _key()
    assert combined_evidence_hash(["a" * 64, "b" * 64]) == combined_evidence_hash(["b" * 64, "a" * 64])
    assert len({key, _key(model_id="m2"), _key(instruction_version="2"), _key(evidence_hash="c" * 64), _key(params={"k": 1})}) == 5
    assert ctl.cache_get(OWNER, pid, key) is None
    assert ctl.cache_put(h, key, **CACHE | {"evidence_hash": "e"}, output={"v": 1}) is True
    assert ctl.cache_get(OWNER, pid, key) == {"v": 1}
    assert ctl.cache_get(OWNER, other, key) is None                                   # projects never share cached results
    assert ctl.cache_put(h, key, **CACHE | {"evidence_hash": "e"}, output={"v": 2}) is False   # live entry: first writer wins
    assert ctl.cache_get(OWNER, pid, key) == {"v": 1}
    assert q(dsn, "SELECT hit_count FROM result_cache WHERE project_id = %s", (pid,))[0]["hit_count"] == 2


def test_expired_cache_entry_is_replaced_not_stuck(ctl, dsn):
    """Regression: an expired row used to block put() forever, so the key stayed a permanent miss."""
    pid = seed(dsn)
    h = start(ctl, pid)
    key, fields = _key(), CACHE | {"evidence_hash": "e"}
    assert ctl.cache_put(h, key, **fields, output={"v": 1}, ttl=timedelta(hours=1)) is True
    q(dsn, "UPDATE result_cache SET expires_at = clock_timestamp() - interval '1 second' WHERE project_id = %s", (pid,))
    assert ctl.cache_get(OWNER, pid, key) is None                                     # expired is a miss
    assert ctl.cache_put(h, key, **fields, output={"v": 2}, ttl=timedelta(hours=1)) is True   # ...and can be refreshed
    assert ctl.cache_get(OWNER, pid, key) == {"v": 2}
    row = q(dsn, "SELECT hit_count, expires_at > clock_timestamp() AS live FROM result_cache WHERE project_id = %s", (pid,))[0]
    assert row == {"hit_count": 1, "live": True}                               # counter reset for the new value
    assert ctl.cache_put(h, key, **fields, output={"v": 3}, ttl=timedelta(hours=1)) is False  # live again: not overwritten
    assert ctl.cache_get(OWNER, pid, key) == {"v": 2}


# ---------------------------------------------------------------- reports: stale verifications
def _claim(dsn, pid, run_id):
    with psycopg.connect(dsn + OPTS) as c:
        paper = new_paper(c, pid)
        eid = new_evidence(c, pid, paper)
        claim = new_claim(c, pid, paper, eid)
        return dict(paper=paper, eid=eid, claim=claim, ver=new_verification(c, pid, claim, run_id, eid))


def _reverify(dsn, pid, run_id, k, verdict="PASS"):
    with psycopg.connect(dsn + OPTS) as c:
        return new_verification(c, pid, k["claim"], run_id, k["eid"], verdict=verdict)


def _report(ctl, h, k, ver=None, eid=None, claim=None, status="draft"):
    cite = Citation(claim_id=claim or k["claim"], verification_id=ver or k["ver"], evidence_id=eid or k["eid"])
    return ctl.create_report(h, SynthesisPayload(kind="synthesis", status=status, statements=[{"kind": "finding", "text": "A holds.", "citations": [cite]}]))


def _kinds(exc):
    return [p["kind"] for p in exc.value.problems]


def test_report_with_current_pass_verification_validates(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    k = _claim(dsn, pid, h.run_id)
    rid = _report(ctl, h, k)
    assert ctl.validate_report(h, rid) == "validated"
    assert q(dsn, "SELECT count(*) AS n FROM report_citations WHERE report_id = %s", (rid,))[0]["n"] == 1
    assert ctl.report_staleness(OWNER, pid, rid) == []
    assert q(dsn, "SELECT status FROM reports WHERE report_id = %s", (rid,))[0]["status"] == "validated"


def test_stale_verification_cannot_enter_a_newly_validated_report(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    k = _claim(dsn, pid, h.run_id)
    stale_report = _report(ctl, h, k)                                          # drafted citing verification #1
    v2 = _reverify(dsn, pid, h.run_id, k)                                      # claim is re-verified afterwards
    with pytest.raises(ReportValidationError) as e:
        ctl.validate_report(h, stale_report)
    assert _kinds(e) == ["stale"]
    assert q(dsn, "SELECT count(*) AS n FROM report_citations WHERE report_id = %s", (stale_report,))[0]["n"] == 0
    assert q(dsn, "SELECT status FROM reports WHERE report_id = %s", (stale_report,))[0]["status"] == "draft"
    assert ctl.validate_report(h, _report(ctl, h, k, ver=v2)) == "validated"   # citing the current one works


def test_validated_report_becomes_stale_when_a_claim_is_later_failed(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    k = _claim(dsn, pid, h.run_id)
    rid = _report(ctl, h, k)
    ctl.validate_report(h, rid)
    with connect(dsn) as c:
        assert Repository(c).verified_paper_count(pid) == 1
    fail = _reverify(dsn, pid, h.run_id, k, verdict="FAIL")
    assert [p["kind"] for p in ctl.report_staleness(OWNER, pid, rid)] == ["stale"]    # export gate would refuse
    with connect(dsn) as c:
        assert Repository(c).verified_paper_count(pid) == 0                   # and the paper no longer counts toward the target
    with pytest.raises(ReportValidationError) as e:
        ctl.validate_report(h, _report(ctl, h, k, ver=fail))
    assert _kinds(e) == ["not_pass"]


def test_report_citation_problems_cover_evidence_retraction_and_foreign_claims(ctl, dsn):
    pid, other = seed(dsn), seed(dsn)
    h, ho = start(ctl, pid), start(ctl, other)
    k, ko = _claim(dsn, pid, h.run_id), _claim(dsn, other, ho.run_id)
    with psycopg.connect(dsn + OPTS) as c:                                     # evidence linked to the claim but not covered by its verification
        e2 = new_evidence(c, pid, k["paper"], content="Second passage.")
        c.execute("INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)", (pid, k["paper"], k["claim"], e2))
    with pytest.raises(ReportValidationError) as e:
        ctl.validate_report(h, _report(ctl, h, k, eid=e2))
    assert _kinds(e) == ["evidence_not_verified"]
    with pytest.raises(ReportValidationError) as e:                            # another project's verified claim
        ctl.validate_report(h, _report(ctl, h, ko))
    assert _kinds(e) == ["unverified"]
    q(dsn, "UPDATE papers SET retraction_status = 'retracted' WHERE paper_id = %s", (k["paper"],))
    with pytest.raises(ReportValidationError) as e:
        ctl.validate_report(h, _report(ctl, h, k))
    assert _kinds(e) == ["retracted"]
