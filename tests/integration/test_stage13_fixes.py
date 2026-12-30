"""Stage 13 focused fixes. Offline fixtures only: no Ollama, no network, no paid API, no research run on the real project.
Covers: target slots vs rejected papers (history kept, daily cap kept), blocked-run reason, claim-type and reported-context rules,
and skipping the search when enough papers already wait."""
import uuid
import pytest
from backend.researchmind.adapters.fixture import FixtureModel, FixtureSource, make_candidate
from backend.researchmind.api import create_app
from backend.researchmind.contracts import Verdict
from backend.researchmind.controller import Principal
from backend.researchmind.errors import RunBlocked
from backend.researchmind.llm_dto import AnalysisClaimOut, AnalysisOut, classify_claim, ground_context, resolve_analysis
from backend.researchmind.pipeline import Pipeline
from .test_api import HASHES, PLAN, approve, auth, client, make_project
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db
TEXT = {k: f"Method {k.upper()} improves accuracy by {n}% on benchmark {k}." for k, n in (("a", 11), ("b", 12), ("c", 13))}


# papers are admitted in a fixed order (insert time, then paper id); name them by that order so the tests do not depend on a hash
FIRST, BAD, LAST = sorted(TEXT, key=lambda k: make_candidate(k, "t", "x").paper_id.int)


def pipe(ctl, fail=()):
    src = FixtureSource([make_candidate(k, f"Paper {k}", t, doi=f"10.1/{k}") for k, t in TEXT.items()], as_source="openalex")
    model = FixtureModel(price_microusd=0, scripts={"verdict": {TEXT[k]: Verdict.FAIL for k in fail}})
    return Pipeline(ctl, src, model, estimates={"analysis": 0, "verification": 0, "synthesis": 0}), src


def go(ctl, p, pid):
    return p.run_cycle(Principal("alice"), uuid.UUID(str(pid)), "run-" + uuid.uuid4().hex, worker_id="t")


def setup(ctl, **plan):
    c = client(create_app(ctl, token_hashes=HASHES, pipeline_factory=lambda: None))
    pid = make_project(c, plan={**PLAN, "timezone": "UTC", "stopping_criteria": ["x"], **plan})
    approve(c, pid)
    return c, pid


def states(dsn, pid):
    return {r["title"][-1]: r["status"] for r in q(dsn, "SELECT title, status FROM papers WHERE project_id = %s", (pid,))}


def test_a_rejected_paper_frees_its_target_slot_but_keeps_its_history(ctl, dsn):
    c, pid = setup(ctl, target_papers=2, daily_cap=5)
    p, _ = pipe(ctl, fail=[BAD])
    go(ctl, p, pid)
    assert states(dsn, pid)[LAST] == "queued"  # the first two took both slots, the last waits
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["verified_papers"] == 1 and st["admission"]["rejected_papers"] == 1 and st["admission"]["open_slots"] == 1 and st["runs_needed"] is True
    go(ctl, p, pid)  # b's slot is free: c is admitted and verified
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["verified_papers"] == 2 and st["target_met"] and st["admission"]["queued_papers"] == 0
    kept = q(dsn, "SELECT p.accepted_at IS NOT NULL AS acc, count(c.claim_id) AS claims, "
                  "(SELECT count(*) FROM verifications v WHERE v.project_id = p.project_id AND v.verdict = 'FAIL') AS fails "
                  "FROM papers p JOIN claims c USING (project_id, paper_id) WHERE p.project_id = %s AND p.title = 'Paper ' || %s GROUP BY 1, 3", (pid, BAD))
    assert kept and kept[0]["acc"] and kept[0]["claims"] == 1 and kept[0]["fails"] == 1  # nothing deleted or rewritten


def test_the_daily_cap_still_applies_and_the_blocked_reason_is_shown(ctl, dsn):
    c, pid = setup(ctl, target_papers=3, daily_cap=2)
    p, _ = pipe(ctl, fail=[BAD])
    go(ctl, p, pid)
    assert states(dsn, pid)[LAST] == "queued"  # the rejected paper still used one of today's two admissions
    st = c.get(f"/v1/projects/{pid}", headers=auth()).json()["stopping"]
    assert st["admission"]["accepted_today"] == 2 and st["admission"]["open_slots"] == 2
    assert st["runs_needed"] is False and st["blocked_by"] == "daily_cap" and "daily cap reached: 2 of 2" in st["reason"] and "UTC" in st["reason"]
    with pytest.raises(RunBlocked):
        ctl.start_run(Principal("alice"), uuid.UUID(pid), "blocked-run-001", worker_id="t")
    r = c.post(f"/v1/projects/{pid}/runs", headers=auth(key="blocked-run-002"))
    assert r.status_code == 409 and r.json() == {"error": "run_blocked"}
    assert states(dsn, pid)[LAST] == "queued"
    assert len(c.get(f"/v1/projects/{pid}/runs", headers=auth()).json()["runs"]) == 1


def test_no_search_is_run_when_enough_queued_papers_wait(ctl, dsn):
    c, pid = setup(ctl, target_papers=2, daily_cap=5)
    p, _ = pipe(ctl, fail=[BAD])
    go(ctl, p, pid)
    n = lambda: q(dsn, "SELECT count(*) AS n FROM tasks WHERE project_id = %s AND agent_id = 'research'", (pid,))[0]["n"]
    assert n() == 1  # the first run had nothing waiting, so it searched
    go(ctl, p, pid)  # one slot open and one paper queued: admit it, do not search again
    assert n() == 1
    cps = q(dsn, "SELECT state FROM checkpoints WHERE project_id = %s ORDER BY version", (pid,))
    assert [r["state"]["search_skipped"] for r in cps] == [False, True]


def test_claim_type_separates_review_method_from_empirical_findings():
    survey = "We systematically review 141 primary studies on multi-agent debate."
    assert classify_claim("empirical_finding", survey, survey, False) == "method_contribution"
    assert classify_claim("empirical_finding", "The survey covers 141 primary studies.", "141 primary studies", False) == "method_contribution"
    assert classify_claim("empirical_finding", "The field has implicitly converged on a narrow design pattern.", "x", False) == "background"
    res = "PEAR improves accuracy by 8% over existing approaches."
    assert classify_claim("empirical_finding", res, res, True) == "empirical_finding"  # a measured result stays a finding
    assert classify_claim("empirical_finding", "Debate lowers error on SyntheticMath.", "q", False) == "empirical_finding"
    assert classify_claim("background", survey, survey, False) == "background" and classify_claim("unclassified", survey, survey, False) == "unclassified"


def test_reported_context_is_kept_only_when_the_evidence_states_it():
    ev = "We evaluate on SyntheticMath with GPT-4 agents over 3 runs and report accuracy."
    got = ground_context({"dataset": "SyntheticMath", "models": "Llama-3 70B", "runs": "3 runs", "metric": "accuracy", "baselines": None, "setting": " "}, ev)
    assert got == {"dataset": "SyntheticMath", "runs": "3 runs", "metric": "accuracy"}  # the invented model and the empty values are dropped
    assert ground_context({"dataset": "SyntheticMath"}, "No setting is given here.") == {}
    ids = {"E1": uuid.uuid4()}
    out = AnalysisOut(depth="L1", summary="s", claims=[AnalysisClaimOut(statement=ev, claim_kind="author_report", claim_type="empirical_finding", evidence=["E1"],
                                                                         quote=ev, context={"dataset": "SyntheticMath", "models": "Llama-3 70B"}, limitations=[], uncertainty="u")])
    assert resolve_analysis(out, paper_id=uuid.uuid4(), evidence_handles=ids, evidence_text={"E1": ev}).claims[0].context == {"dataset": "SyntheticMath"}
    assert resolve_analysis(out, paper_id=uuid.uuid4(), evidence_handles=ids).claims[0].context == {"dataset": "SyntheticMath", "models": "Llama-3 70B"}
