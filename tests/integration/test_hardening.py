from datetime import date, datetime, timedelta, timezone
from uuid import uuid4
import psycopg
import pytest
from psycopg import errors as E
from .helpers import (cite_sql, fails, full_chain, new_claim, new_evidence, new_paper, new_project, new_report, new_run,
                      new_task, new_verification)

pytestmark = pytest.mark.db


# ---------------------------------------------------------------- migrations
def test_all_migrations_recorded_and_extension_present(conn):
    names = [r[0] for r in conn.execute("SELECT filename FROM public.rm_migrations ORDER BY filename")]
    assert names == ["001_core.sql", "002_vectors_optional.sql", "003_hardening.sql", "004_stage8.sql", "005_api.sql", "006_claim_types.sql", "007_model_routing.sql", "008_accounts.sql", "009_mail_api_mode.sql"]
    assert conn.execute("SELECT count(*) FROM pg_extension WHERE extname = 'vector'").fetchone()[0] == 1


# ---------------------------------------------------------------- basic integrity (duplicates, cross-project)
def test_duplicate_primary_key_rejected(conn):
    pid = new_project(conn)
    fails(conn, E.UniqueViolation, "INSERT INTO projects (project_id, owner_id, title) VALUES (%s, 'o', 't')", (pid,))


def test_duplicate_run_idempotency_key_rejected(conn):
    pid = new_project(conn)
    new_run(conn, pid, key="k")
    conn.execute("UPDATE runs SET status = 'committed', completed_at = clock_timestamp() WHERE project_id = %s", (pid,))
    fails(conn, E.UniqueViolation, "INSERT INTO runs (project_id, run_id, plan_version, idem_key, status, trigger_kind) "
          "VALUES (%s, %s, 1, 'k', 'queued', 'manual')", (pid, uuid4()))


def test_overlapping_open_runs_rejected_but_sequential_runs_allowed(conn):
    pid = new_project(conn)
    run = new_run(conn, pid)
    fails(conn, E.UniqueViolation, "INSERT INTO runs (project_id, run_id, plan_version, idem_key, status, trigger_kind) "
          "VALUES (%s, %s, 1, 'second', 'queued', 'manual')", (pid, uuid4()))
    conn.execute("UPDATE runs SET status = 'committed', completed_at = clock_timestamp() WHERE run_id = %s", (run,))
    new_run(conn, pid)  # allowed once the first run is closed


def test_cross_project_references_rejected(conn):
    a, b = new_project(conn), new_project(conn)
    paper_a = new_paper(conn, a)
    ev_a = new_evidence(conn, a, paper_a)
    # claim in B pointing at A's paper
    fails(conn, E.ForeignKeyViolation, "INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty) "
          "VALUES (%s, %s, %s, 's', 'author_report', '{}', 'q', 'u')", (b, paper_a, uuid4()))
    # B's claim linked to A's evidence
    paper_b = new_paper(conn, b)
    claim_b = uuid4()
    conn.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty) "
                 "VALUES (%s, %s, %s, 's', 'author_report', '{}', 'q', 'u')", (b, paper_b, claim_b))
    fails(conn, E.ForeignKeyViolation, "INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)",
          (b, paper_b, claim_b, ev_a))
    # B's version link to A's paper
    fails(conn, E.ForeignKeyViolation, "UPDATE papers SET version_of_paper_id = %s WHERE project_id = %s AND paper_id = %s", (paper_a, b, paper_b))


# ---------------------------------------------------------------- approval gates (A8)
def test_run_requires_active_project_with_approved_plan(conn):
    for kwargs in (dict(approved=False, active=False), dict(approved=True, active=False)):
        pid = new_project(conn, **kwargs)
        fails(conn, E.CheckViolation, "INSERT INTO runs (project_id, run_id, plan_version, idem_key, status, trigger_kind) "
              "VALUES (%s, %s, 1, 'k', 'queued', 'manual')", (pid, uuid4()))


def test_project_cannot_be_activated_without_approved_plan(conn):
    pid = new_project(conn, approved=False, active=False)
    fails(conn, E.CheckViolation, "UPDATE projects SET status = 'ACTIVE', active_plan_version = 1 WHERE project_id = %s", (pid,))
    fails(conn, E.CheckViolation, "UPDATE projects SET status = 'ACTIVE' WHERE project_id = %s", (pid,))  # no plan at all


def test_approved_plan_is_immutable(conn):
    pid = new_project(conn)
    fails(conn, E.RestrictViolation, "UPDATE plan_versions SET scope = 'wider' WHERE project_id = %s", (pid,))
    fails(conn, E.RestrictViolation, "DELETE FROM plan_versions WHERE project_id = %s", (pid,))


def test_approval_audit_trail_is_append_only(conn):
    pid = new_project(conn)
    conn.execute("INSERT INTO approval_events (project_id, event_id, event_kind, plan_version, actor, approved) "
                 "VALUES (%s, %s, 'plan_approval', 1, 'owner', true)", (pid, uuid4()))
    fails(conn, E.RestrictViolation, "UPDATE approval_events SET approved = false WHERE project_id = %s", (pid,))


# ---------------------------------------------------------------- leases (A2)
def test_lease_takeover_and_stale_worker_refused(conn):
    pid = new_project(conn)
    run = new_run(conn, pid)
    ttl = timedelta(minutes=5)
    assert conn.execute("SELECT acquire_run_lease(%s, %s, 'w1', %s)", (pid, run, ttl)).fetchone()[0] == 1
    fails(conn, E.ObjectNotInPrerequisiteState, "SELECT acquire_run_lease(%s, %s, 'w2', %s)", (pid, run, ttl))  # still held
    ckpt = ("INSERT INTO checkpoints (project_id, version, run_id, state, next_action, lease_epoch) "
            "VALUES (%s, %s, %s, '{}', '{}', %s)")
    conn.execute(ckpt, (pid, 1, run, 1))                                        # holder commits
    conn.execute("UPDATE runs SET lease_until = clock_timestamp() - interval '1 second' WHERE run_id = %s", (run,))  # w1 crashed
    assert conn.execute("SELECT acquire_run_lease(%s, %s, 'w2', %s)", (pid, run, ttl)).fetchone()[0] == 2
    fails(conn, E.ObjectNotInPrerequisiteState, ckpt, (pid, 2, run, 1))       # w1 wakes up: refused
    fails(conn, E.ObjectNotInPrerequisiteState, "SELECT release_run(%s, %s, 'w1', 1, 'committed')", (pid, run))
    conn.execute(ckpt, (pid, 2, run, 2))                                        # w2 commits
    conn.execute("SELECT renew_run_lease(%s, %s, 'w2', 2, %s)", (pid, run, ttl))
    conn.execute("SELECT release_run(%s, %s, 'w2', 2, 'committed')", (pid, run))
    assert conn.execute("SELECT status, lease_until FROM runs WHERE run_id = %s", (run,)).fetchone()[0] == "committed"
    new_run(conn, pid)  # project is not blocked after the run is released


def test_checkpoint_refused_after_lease_expiry_without_takeover(conn):
    pid = new_project(conn)
    run = new_run(conn, pid)
    conn.execute("SELECT acquire_run_lease(%s, %s, 'w1', %s)", (pid, run, timedelta(minutes=5)))
    conn.execute("UPDATE runs SET lease_until = clock_timestamp() - interval '1 second' WHERE run_id = %s", (run,))
    fails(conn, E.ObjectNotInPrerequisiteState, "INSERT INTO checkpoints (project_id, version, run_id, state, next_action, lease_epoch) "
          "VALUES (%s, 1, %s, '{}', '{}', 1)", (pid, run))


# ---------------------------------------------------------------- citations (A3) and append-only evidence
def test_pass_citation_accepted(conn):
    c = full_chain(conn)
    conn.execute(cite_sql(), (c["pid"], c["report"], c["claim"], c["eid"], c["ver"]))


def test_fail_verdict_cannot_be_cited(conn):
    c = full_chain(conn)
    claim2 = new_claim(conn, c["pid"], c["paper"], c["eid"])
    bad = new_verification(conn, c["pid"], claim2, c["run"], c["eid"], verdict="FAIL")
    fails(conn, E.ForeignKeyViolation, cite_sql(), (c["pid"], c["report"], claim2, c["eid"], bad))


def test_superseded_verification_cannot_be_cited(conn):
    c = full_chain(conn)
    new_verification(conn, c["pid"], c["claim"], c["run"], c["eid"], verdict="FAIL")  # newer verdict overrides the old PASS
    fails(conn, E.CheckViolation, cite_sql(), (c["pid"], c["report"], c["claim"], c["eid"], c["ver"]))


def test_retracted_paper_cannot_be_cited(conn):
    c = full_chain(conn, retraction="retracted")
    fails(conn, E.CheckViolation, cite_sql(), (c["pid"], c["report"], c["claim"], c["eid"], c["ver"]))


@pytest.mark.parametrize("sql", [
    "UPDATE evidence SET locator = 'x' WHERE project_id = %s",
    "DELETE FROM evidence WHERE project_id = %s",
    "UPDATE claims SET statement = 'edited' WHERE project_id = %s",
    "UPDATE verifications SET verdict = 'FAIL' WHERE project_id = %s",
    "DELETE FROM verification_evidence WHERE project_id = %s",
])
def test_evidence_trail_is_append_only(conn, sql):
    c = full_chain(conn)
    fails(conn, E.RestrictViolation, sql, (c["pid"],))


def test_truncate_of_evidence_is_refused(conn):
    full_chain(conn)
    fails(conn, E.RestrictViolation, "TRUNCATE evidence CASCADE")


def test_evidence_hash_must_match_content(conn):
    pid = new_project(conn)
    paper = new_paper(conn, pid)
    fails(conn, E.CheckViolation, "INSERT INTO evidence (project_id, paper_id, evidence_id, access_level, source_url, locator, content, "
          "retrieved_at, content_hash) VALUES (%s, %s, %s, 'E1', 'https://e.org', 'a', 'real text', now(), %s)", (pid, paper, uuid4(), "a" * 64))


def test_claim_requires_quote_uncertainty_and_derivation(conn):
    pid = new_project(conn)
    paper = new_paper(conn, pid)
    base = "INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty, derivation) VALUES (%s, %s, %s, 's', %s, '{}', %s, %s, %s)"
    fails(conn, E.CheckViolation, base, (pid, paper, uuid4(), "author_report", " ", "u", None))
    fails(conn, E.CheckViolation, base, (pid, paper, uuid4(), "author_report", "q", "", None))
    fails(conn, E.CheckViolation, base, (pid, paper, uuid4(), "derived", "q", "u", None))
    conn.execute(base, (pid, paper, uuid4(), "derived", "q", "u", "80-70=10 points"))


# ---------------------------------------------------------------- budget, debate cap, relations, cycles
def test_budget_cannot_exceed_ceiling(conn):
    pid = new_project(conn, budget=1000)
    conn.execute("UPDATE budget_accounts SET reserved_microusd = 600, confirmed_spend_microusd = 400 WHERE project_id = %s", (pid,))
    fails(conn, E.CheckViolation, "UPDATE budget_accounts SET reserved_microusd = 601 WHERE project_id = %s", (pid,))


def _two_claims(conn, pid, paper, eid):
    a, b = sorted([new_claim(conn, pid, paper, eid), new_claim(conn, pid, paper, eid)])
    return a, b


def test_relation_pairs_are_canonical_unique_and_debate_is_capped(conn):
    pid = new_project(conn, max_debate=2)
    run = new_run(conn, pid)
    paper = new_paper(conn, pid)
    eid = new_evidence(conn, pid, paper)
    a, b = _two_claims(conn, pid, paper, eid)
    rel = uuid4()
    ins = ("INSERT INTO claim_relations (project_id, relation_id, run_id, left_claim_id, right_claim_id, relation_type, rationale, "
           "context_comparison) VALUES (%s, %s, %s, %s, %s, 'DIRECT_CONTRADICTION', 'r', '{}')")
    fails(conn, E.CheckViolation, ins, (pid, uuid4(), run, b, a))        # reversed pair
    conn.execute(ins, (pid, rel, run, a, b))
    fails(conn, E.UniqueViolation, ins, (pid, uuid4(), run, a, b))       # duplicate pair
    rounds = "INSERT INTO debate_rounds (project_id, relation_id, round_no, agent_id, assessment) VALUES (%s, %s, %s, 'verification', '{}')"
    for n in (0, 1, 2):
        conn.execute(rounds, (pid, rel, n))
    fails(conn, E.CheckViolation, rounds, (pid, rel, 3))                 # beyond approved cap
    claim_rounds = "INSERT INTO claim_debate_rounds (project_id, run_id, claim_id, round_no, agent_id, assessment) VALUES (%s, %s, %s, %s, 'verification', '{}')"
    conn.execute(claim_rounds, (pid, run, a, 2))
    fails(conn, E.CheckViolation, claim_rounds, (pid, run, a, 3))        # verification disputes are capped too


def test_task_dependency_cycles_rejected(conn):
    pid = new_project(conn)
    run = new_run(conn, pid)
    t1, t2, t3 = (new_task(conn, pid, run) for _ in range(3))
    dep = "INSERT INTO task_dependencies (project_id, run_id, task_id, prerequisite_id) VALUES (%s, %s, %s, %s)"
    conn.execute(dep, (pid, run, t1, t2))   # t1 needs t2
    conn.execute(dep, (pid, run, t2, t3))   # t2 needs t3
    fails(conn, E.CheckViolation, dep, (pid, run, t3, t1))  # t3 needs t1 -> cycle
    conn.execute(dep, (pid, run, t1, t3))   # a diamond is fine


# ---------------------------------------------------------------- quotas and paper identity (A7, B)
def test_accepted_papers_need_timestamp_and_unaccepted_must_not_have_one(conn):
    pid = new_project(conn)
    ins = ("INSERT INTO papers (project_id, paper_id, title, publication_type, canonical_url, status, accepted_at) "
           "VALUES (%s, %s, 'T', 'unknown', 'https://e.org', %s, %s)")
    fails(conn, E.CheckViolation, ins, (pid, uuid4(), "pending_evidence", None))
    fails(conn, E.CheckViolation, ins, (pid, uuid4(), "queued", datetime.now(timezone.utc)))
    conn.execute(ins, (pid, uuid4(), "queued", None))


def test_local_day_uses_plan_timezone(conn):
    pid = new_project(conn, tz="Asia/Jerusalem")
    late_utc = datetime(2026, 3, 1, 22, 30, tzinfo=timezone.utc)  # 00:30 next day in Jerusalem (UTC+2)
    assert conn.execute("SELECT local_day(%s, %s)", (pid, late_utc)).fetchone()[0] == date(2026, 3, 2)
    assert conn.execute("SELECT local_day(%s, %s)", (pid, late_utc - timedelta(hours=1))).fetchone()[0] == date(2026, 3, 1)


def test_paper_cannot_be_its_own_version(conn):
    pid = new_project(conn)
    paper = new_paper(conn, pid)
    fails(conn, E.CheckViolation, "UPDATE papers SET version_of_paper_id = paper_id WHERE paper_id = %s", (paper,))


# ---------------------------------------------------------------- rollback
def test_failed_transaction_leaves_no_partial_rows(conn):
    pid = uuid4()
    with pytest.raises(E.ForeignKeyViolation):
        with conn.transaction():
            conn.execute("INSERT INTO projects (project_id, owner_id, title) VALUES (%s, 'o', 't')", (pid,))
            conn.execute("INSERT INTO papers (project_id, paper_id, title, publication_type, canonical_url, status) "
                         "VALUES (%s, %s, 'T', 'unknown', 'https://e.org', 'candidate')", (pid, uuid4()))
            conn.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty) "
                         "VALUES (%s, %s, %s, 's', 'author_report', '{}', 'q', 'u')", (pid, uuid4(), uuid4()))  # no such paper
    assert conn.execute("SELECT count(*) FROM projects WHERE project_id = %s", (pid,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM papers WHERE project_id = %s", (pid,)).fetchone()[0] == 0
