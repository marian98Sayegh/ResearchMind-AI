"""The generated n8n workflow: disabled, scheduled 07:00 Asia/Jerusalem, secret-free, scoped to one project. Pure unit tests (no n8n, no Docker, no network)."""
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from scripts.build_n8n_workflow import CREDENTIAL, CRON, DEFAULT_BASE, TZ, build

PID = "00000000-0000-4000-8000-000000000001"
FILE = Path(__file__).resolve().parents[2] / "n8n" / "researchmind_v21_daily.workflow.json"


def test_the_workflow_is_disabled_separate_from_v1_and_scheduled_at_0700_jerusalem():
    wf = build(PID)
    assert wf["active"] is False and wf["name"] == "ResearchMind V2.1 daily research" and wf["settings"]["timezone"] == "Asia/Jerusalem"
    trig = next(n for n in wf["nodes"] if n["type"] == "n8n-nodes-base.scheduleTrigger")
    assert trig["parameters"]["rule"]["interval"] == [{"field": "cronExpression", "expression": "0 7 * * *"}] and CRON == "0 7 * * *" and TZ == "Asia/Jerusalem"
    assert "id" not in wf  # an import creates a NEW workflow; it can never overwrite an existing (V1) one


def test_it_contains_no_secret_and_only_this_projects_urls():
    text = json.dumps(build(PID))
    assert not re.search(r"Bearer\s+\S{8,}|sk-[A-Za-z0-9]|password|api[_-]?key|[A-Za-z0-9_-]{40,}", text, re.I), "no token or key may appear in the workflow"
    urls = [n["parameters"]["url"] for n in build(PID)["nodes"] if n["type"].endswith("httpRequest")]
    assert urls and all(u.lstrip("=").startswith(f"{DEFAULT_BASE}/v1/projects/{PID}/") for u in urls)
    assert all(n["credentials"]["httpHeaderAuth"]["name"] == CREDENTIAL for n in build(PID)["nodes"] if n["type"].endswith("httpRequest"))
    assert not any("/reports" in u or "/decision" in u or "/routing" in u or "/plan-versions" in u for u in urls)  # it can only check eligibility and start/read runs


def test_the_committed_file_matches_the_generator_and_stays_disabled():
    wf = json.loads(FILE.read_text(encoding="utf-8"))
    assert wf["active"] is False and wf == build(wf["nodes"][1]["parameters"]["url"].split("/projects/")[1].split("/")[0])


def test_the_schedule_fires_once_a_day_at_0700_local_time_in_winter_and_summer():
    z = ZoneInfo(TZ)
    def next_fire(after: datetime) -> datetime:  # '0 7 * * *' in the workflow's timezone
        d = after.astimezone(z)
        t = d.replace(hour=7, minute=0, second=0, microsecond=0)
        return t if t > d else (d + timedelta(days=1)).replace(hour=7, minute=0, second=0, microsecond=0)
    for day, utc_hour in ((datetime(2026, 1, 15, tzinfo=timezone.utc), 5), (datetime(2026, 7, 15, tzinfo=timezone.utc), 4)):  # IST UTC+2, IDT UTC+3
        f = next_fire(day)
        assert f.hour == 7 and f.astimezone(timezone.utc).hour == utc_hour
        assert next_fire(f) - f in (timedelta(days=1), timedelta(hours=23), timedelta(hours=25))
