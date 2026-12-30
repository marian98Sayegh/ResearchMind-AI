"""Run ONE live pilot cycle. Billed and networked: refuses to run without --confirm-live. Never run by tests or CI.
Needs RM_DB_NAME (a migrated database). Usage: python scripts/run_pilot.py --project <uuid> --owner <user> --key <idempotency-key> --confirm-live"""
import argparse
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.controller import Controller, Principal  # noqa: E402
from backend.researchmind.pilot import build_live_pipeline  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--project", required=True), p.add_argument("--owner", required=True), p.add_argument("--key", required=True)
p.add_argument("--confirm-live", action="store_true")
a = p.parse_args()
if not a.confirm_live:
    sys.exit("refusing: this performs live, billed API calls. Re-run with --confirm-live after reviewing the plan and caps.")
res = build_live_pipeline(Controller(settings.dsn(os.environ["RM_DB_NAME"]))).run_cycle(Principal(a.owner), a.project, a.key, worker_id="pilot")
print(res)
