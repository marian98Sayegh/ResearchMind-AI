"""The deployment files keep their safety settings and hold no credential (static; nothing is deployed or contacted)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_deployment_files_pass_the_static_check():
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "check_deploy_config.py")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_image_runs_unprivileged_and_bakes_in_no_secret():
    d = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^USER rm$", d, re.M) and "EXPOSE" in d
    assert not re.search(r"^(ENV|ARG)\s+\S*(PASSWORD|SECRET|TOKEN|API_KEY|DATABASE_URL)", d, re.M | re.I)
    assert "requirements-live" not in d  # no provider client ships in the public demo image
    assert ".env" in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()


def test_no_workflow_schedules_research_and_the_deploy_workflows_deploy_nothing():
    for f in (ROOT / ".github" / "workflows").glob("*.yml"):
        t = f.read_text(encoding="utf-8")
        assert "serve_api.py" not in t and "run_pilot" not in t and "run_cycle" not in t, f.name
        if f.name in ("deploy-check.yml", "warm-up.yml"):
            assert "schedule:" not in t and "secrets." not in t, f.name


def test_the_dashboard_has_a_valid_favicon_that_the_page_policy_allows():
    import xml.etree.ElementTree as ET
    svg = ROOT / "frontend" / "public" / "favicon.svg"
    assert ET.parse(svg).getroot().tag.endswith("svg") and svg.stat().st_size < 4096   # well-formed, tiny, no script
    assert b"<script" not in svg.read_bytes().lower()
    page = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<link rel="icon" type="image/svg\+xml" href="/favicon\.svg"', page)
    assert "img-src 'self'" in page   # the page's own policy lets it load from the same origin
