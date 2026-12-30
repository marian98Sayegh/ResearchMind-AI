"""Minimal row builders for database tests (SQL only; no application logic)."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from backend.researchmind.contracts import content_sha256

ACCEPTED = ("pending_evidence", "analyzed", "reviewed")


def fails(conn, exc, sql, params=()):
    """Assert the statement raises exc, inside a savepoint so the test transaction stays usable."""
    with pytest.raises(exc):
        with conn.transaction():
            conn.execute(sql, params)


def new_project(conn, *, approved=True, active=True, budget=1_000_000, max_debate=2, tz="Asia/Jerusalem", target=10, daily=5, concurrency=2):
    pid = uuid4()
    conn.execute("INSERT INTO projects (project_id, owner_id, title) VALUES (%s, 'owner', 't')", (pid,))
    conn.execute("INSERT INTO plan_versions (project_id, version, question, scope, approved_sources, allow_preprints, "
                 "target_papers, daily_cap, max_search_attempts, max_debate_rounds, budget_microusd, timezone, "
                 "report_language, stopping_criteria) VALUES (%s, 1, 'Q', 'S', '{fixture}', true, %s, %s, 3, %s, %s, %s, 'en', '[\"c\"]')",
                 (pid, target, daily, max_debate, budget, tz))
    conn.execute("UPDATE plan_versions SET max_concurrency = %s WHERE project_id = %s", (concurrency, pid))
    if approved:
        conn.execute("UPDATE plan_versions SET approved_by = 'owner', approved_at = now() WHERE project_id = %s", (pid,))
    if active:
        conn.execute("UPDATE projects SET status = 'ACTIVE', active_plan_version = 1 WHERE project_id = %s", (pid,))
        conn.execute("INSERT INTO budget_accounts (project_id, ceiling_microusd) VALUES (%s, %s)", (pid, budget))
    return pid


def new_run(conn, pid, key=None):
    rid = uuid4()
    conn.execute("INSERT INTO runs (project_id, run_id, plan_version, idem_key, status, trigger_kind) "
                 "VALUES (%s, %s, 1, %s, 'queued', 'manual')", (pid, rid, key or str(rid)))
    return rid


def new_paper(conn, pid, status="pending_evidence", retraction="none"):
    paper = uuid4()
    accepted_at = datetime.now(timezone.utc) if status in ACCEPTED else None
    conn.execute("INSERT INTO papers (project_id, paper_id, title, publication_type, canonical_url, status, accepted_at, "
                 "retraction_status) VALUES (%s, %s, 'T', 'unknown', 'https://example.org/p', %s, %s, %s)",
                 (pid, paper, status, accepted_at, retraction))
    return paper


def new_evidence(conn, pid, paper, content="Accuracy rose from 70% to 80%."):
    eid = uuid4()
    conn.execute("INSERT INTO evidence (project_id, paper_id, evidence_id, access_level, source_url, locator, content, "
                 "retrieved_at, content_hash) VALUES (%s, %s, %s, 'E1', 'https://example.org/p', 'abstract', %s, now(), %s)",
                 (pid, paper, eid, content, content_sha256(content)))
    return eid


def new_claim(conn, pid, paper, eid):
    cid = uuid4()
    conn.execute("INSERT INTO claims (project_id, paper_id, claim_id, statement, claim_kind, context, quote, uncertainty) "
                 "VALUES (%s, %s, %s, 's', 'author_report', '{}', 'q', 'u')", (pid, paper, cid))
    conn.execute("INSERT INTO claim_evidence (project_id, paper_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)",
                 (pid, paper, cid, eid))
    return cid


def new_verification(conn, pid, claim, run, eid, verdict="PASS"):
    vid = uuid4()
    conn.execute("INSERT INTO verifications (project_id, verification_id, claim_id, run_id, verdict, rationale, "
                 "instruction_version, evidence_snapshot) VALUES (%s, %s, %s, %s, %s, 'r', '1', 'snap')",
                 (pid, vid, claim, run, verdict))
    conn.execute("INSERT INTO verification_evidence (project_id, verification_id, claim_id, evidence_id) VALUES (%s, %s, %s, %s)",
                 (pid, vid, claim, eid))
    return vid


def new_report(conn, pid, run):
    rid = uuid4()
    conn.execute("INSERT INTO reports (project_id, report_id, run_id, status, content) VALUES (%s, %s, %s, 'draft', '{}')",
                 (pid, rid, run))
    return rid


def cite_sql():
    return ("INSERT INTO report_citations (project_id, report_id, claim_id, evidence_id, verification_id) "
            "VALUES (%s, %s, %s, %s, %s)")


def new_task(conn, pid, run):
    tid = uuid4()
    conn.execute("INSERT INTO tasks (project_id, run_id, task_id, agent_id, task_type, status, max_retries, instruction_version, "
                 "input_snapshot, deadline) VALUES (%s, %s, %s, 'research', 't', 'queued', 1, '1', '{}', now() + interval '1 hour')",
                 (pid, run, tid))
    return tid


def full_chain(conn, pid=None, retraction="none"):
    """project -> run -> paper -> evidence -> claim -> PASS verification -> report. Returns a dict of IDs."""
    pid = pid or new_project(conn)
    run = new_run(conn, pid)
    paper = new_paper(conn, pid, retraction=retraction)
    eid = new_evidence(conn, pid, paper)
    claim = new_claim(conn, pid, paper, eid)
    ver = new_verification(conn, pid, claim, run, eid)
    return dict(pid=pid, run=run, paper=paper, eid=eid, claim=claim, ver=ver, report=new_report(conn, pid, run))
