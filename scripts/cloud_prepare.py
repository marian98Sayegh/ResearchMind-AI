"""Release step for the hosted demo: apply the database migrations to the database in DATABASE_URL, then seed the synthetic demo project (idempotent).
Offline: the seed uses the fixture source and model, no network, no model provider, $0. Never prints the connection string."""
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import psycopg  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.controller import Controller  # noqa: E402
from backend.researchmind.demo import seed_demo  # noqa: E402
from backend.researchmind.migrate import apply_migrations  # noqa: E402

if (os.environ.get("RM_DEPLOY_MODE") or "") != "public_demo" or not os.environ.get("DATABASE_URL"):
    sys.exit("refusing: set RM_DEPLOY_MODE=public_demo and DATABASE_URL (this script prepares the hosted demo database only)")
dsn = settings.dsn()
with psycopg.connect(dsn, autocommit=True) as conn:
    print("migrations applied:", apply_migrations(conn) or "nothing new")
print("synthetic demo project:", seed_demo(Controller(dsn)))  # a separate, research-enabled Controller, used only with the offline fixture pipeline
