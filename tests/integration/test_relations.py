"""Stage 7 persistence: relation payloads are committed only for claims whose CURRENT verification is PASS."""
from uuid import uuid4
import psycopg
import pytest
from backend.researchmind.contracts import Agent, Result
from backend.researchmind.errors import InvalidTask
from .helpers import new_claim, new_evidence, new_paper, new_verification
from .test_controller import OPTS, OWNER, claim_one, dsn, q, seed, spec, start, ctl  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db


def _two_claims(dsn, pid, run, verdicts=("PASS", "PASS")):
    ids = []
    with psycopg.connect(dsn + OPTS) as c:
        for v in verdicts:
            paper = new_paper(c, pid)
            e = new_evidence(c, pid, paper)
            k = new_claim(c, pid, paper, e)
            new_verification(c, pid, k, run, e, verdict=v)
            ids.append(k)
    return ids


def _commit(ctl, pid, h, kind, a, b, rtype):
    ctl.enqueue_task(h, spec(agent=Agent.REDUNDANCY if kind == "redundancy" else Agent.CONTRADICTION, task_type=kind, allowed_tools=["embedding_search"]))
    t = claim_one(ctl, h)
    payload = {"kind": kind, "relations": [{"left_claim_id": a, "right_claim_id": b, "relation_type": rtype, "rationale": "r", "context_comparison": {"k": "v"}}]}
    payload |= {"synthesis_recommendation": "s"} if kind == "redundancy" else {"dispute_requires_review": True}
    return ctl.complete_task(h, t, Result(project_id=pid, run_id=t.run_id, task_id=t.task_id, agent_id=t.agent_id, plan_version=t.plan_version,
                                          sop_version=t.sop_version, instruction_version=t.instruction_version, status="SUCCESS", payload=payload))


def test_relations_between_currently_passed_claims_are_stored(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    a, b = _two_claims(dsn, pid, h.run_id)
    _commit(ctl, pid, h, "contradiction", a, b, "DIRECT_CONTRADICTION")
    rows = q(dsn, "SELECT relation_type FROM claim_relations WHERE project_id = %s", (pid,))
    assert [r["relation_type"] for r in rows] == ["DIRECT_CONTRADICTION"]


def test_a_relation_with_an_unverified_claim_is_refused_and_nothing_is_stored(ctl, dsn):
    pid = seed(dsn)
    h = start(ctl, pid)
    a, b = _two_claims(dsn, pid, h.run_id, verdicts=("PASS", "FAIL"))
    with pytest.raises(InvalidTask):
        _commit(ctl, pid, h, "redundancy", a, b, "PARAPHRASE")
    assert q(dsn, "SELECT count(*) AS n FROM claim_relations WHERE project_id = %s", (pid,))[0]["n"] == 0
