"""Explicitly labeled FIXTURE demo data. Everything here is synthetic (invented abstracts, a rule-based stand-in model, zero cost) and lives in its own
database (researchmind_v21_demo), never in the real-research database. The demo exists so the dashboard can be built and tested without live research."""
from .adapters.fixture import FixtureModel, FixtureSource, make_candidate
from .contracts import Plan
from .controller import Controller, Principal
from .pipeline import Pipeline

DEMO_USER = "demo"
DEMO_TITLE = "[FIXTURE DEMO] Majority voting in multi-agent debate (synthetic data)"
DEMO_PLAN = dict(question="Does majority voting help multi-agent debate? (synthetic fixture question)", scope="Synthetic abstracts only; invented for the dashboard demo",
                 approved_sources=["openalex"], allow_preprints=True, target_papers=10, daily_cap=5, max_search_attempts=3, max_debate_rounds=2, budget_microusd=0,
                 timezone="UTC", report_language="en", stopping_criteria=["fixture papers exhausted"])


def demo_candidates():
    """Every title, abstract, record id and URL below is invented. Each abstract opens with the words 'Synthetic demo text:' so that the claims and report
    findings the fixture model derives from it carry the label too; 'SyntheticMath' is a fictional benchmark; the URLs use the reserved example.org domain."""
    syn, lab = "SYNTHETIC: ", "Synthetic demo text: "
    return [
        make_candidate("synthetic-demo-a", syn + "Majority voting and debate accuracy (A)", lab + "Majority voting improves reasoning accuracy by 8% in multi-agent debate on SyntheticMath. Agents debated for three rounds."),
        make_candidate("synthetic-demo-b", syn + "Majority voting and debate accuracy (B)", lab + "Majority voting worsens reasoning accuracy by 5% in multi-agent debate on SyntheticMath. Results held across three seeds."),
        make_candidate("synthetic-demo-c", syn + "Majority voting and debate accuracy (C)", lab + "Majority voting improves reasoning accuracy by 8% in multi-agent debate on SyntheticMath. Five agents were used."),
        make_candidate("synthetic-demo-d", syn + "Minority opinions in debate", lab + "Minority opinions were retained in 3 of 5 debates. The sample was small."),
        make_candidate("synthetic-demo-e", syn + "A paper with no abstract", None),
    ]


def demo_pipeline(ctl: Controller) -> Pipeline:
    return Pipeline(ctl, FixtureSource(demo_candidates(), as_source="openalex"), FixtureModel(price_microusd=0),
                    estimates={"analysis": 0, "verification": 0, "synthesis": 0}, eval_mode="fixture")


def seed_demo(ctl: Controller) -> str:
    """Create and run the demo project through the real controller and pipeline (idempotent: reuses an existing one)."""
    who = Principal(DEMO_USER)
    existing = [p for p in ctl.list_projects(who) if p["title"] == DEMO_TITLE]
    if existing:
        return str(existing[0]["project_id"])
    pid = ctl.create_project(who, DEMO_TITLE, Plan(**DEMO_PLAN))
    ctl.approve_plan(who, pid, 1, approve=True)
    demo_pipeline(ctl).run_cycle(who, pid, "demo-seed-run-1", worker_id="seed")
    return str(pid)
