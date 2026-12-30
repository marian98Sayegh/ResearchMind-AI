"""Seed the FIXTURE demo project into the separate demo database (researchmind_v21_demo). Synthetic data only; idempotent."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.demo import seed_demo  # noqa: E402

settings.load_env()
print("demo project:", seed_demo(Controller(settings.dsn("researchmind_v21_demo"))), "(synthetic fixture data)")
