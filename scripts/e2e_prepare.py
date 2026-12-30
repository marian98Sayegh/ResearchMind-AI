"""Create a FRESH, migrated end-to-end test database (researchmind_v21_e2e) and an empty local mailbox. Drops ONLY a database with that exact name.
Used by frontend/playwright.config.ts; never touches researchmind_v21 or any other database. Refuses port 5432 (via settings.dsn)."""
import shutil
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import psycopg  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.migrate import apply_migrations  # noqa: E402

NAME = "researchmind_v21_e2e"
MAILBOX = Path(__file__).resolve().parents[1] / ".e2e" / "mailbox"

settings.load_env()
with psycopg.connect(settings.dsn("postgres"), autocommit=True) as admin:
    admin.execute(f'DROP DATABASE IF EXISTS "{NAME}" WITH (FORCE)')
    admin.execute(f'CREATE DATABASE "{NAME}"')
with psycopg.connect(settings.dsn(NAME), autocommit=True) as conn:
    print(f"{NAME}: applied {len(apply_migrations(conn))} migrations")
shutil.rmtree(MAILBOX, ignore_errors=True)
MAILBOX.mkdir(parents=True)
