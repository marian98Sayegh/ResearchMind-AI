"""Create (if missing) and migrate an isolated V2.1 development database on the V2.1 server (port 5433). Idempotent; never drops anything.
    python scripts/setup_dev_db.py                      # real research database  (RM_DB_NAME, default researchmind_v21)
    python scripts/setup_dev_db.py --demo               # separate fixture-demo database (researchmind_v21_demo)
Refuses port 5432 (other projects live there) and any name that does not look like a V2.1 database."""
import argparse
import os
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import psycopg  # noqa: E402
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.migrate import apply_migrations  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--demo", action="store_true", help="the separate, explicitly fixture-only demo database")
ap.add_argument("--name")
a = ap.parse_args()
settings.load_env()
name = a.name or ("researchmind_v21_demo" if a.demo else os.environ.get("RM_DB_NAME", "researchmind_v21"))
if not re.fullmatch(r"researchmind_v21[a-z0-9_]*", name):
    sys.exit(f"refusing database name {name!r}: V2.1 databases are named researchmind_v21*")
with psycopg.connect(settings.dsn("postgres"), autocommit=True) as admin:  # settings.dsn already refuses port 5432
    if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
        print(f"database {name} exists")
    else:
        admin.execute(f'CREATE DATABASE "{name}"')
        print(f"created database {name}")
with psycopg.connect(settings.dsn(name), autocommit=True) as conn:
    done = apply_migrations(conn)
    print("applied:", ", ".join(done) if done else "nothing pending (already up to date)")
