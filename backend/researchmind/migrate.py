"""Ordered SQL migration runner.

Per file, ONE transaction does: take advisory lock -> ensure history table -> skip if already applied
(verifying the recorded hash) -> run the file body -> record it in history -> commit. Any failure, including a
failed history insert, rolls back both the DDL and the history row. A transaction-level advisory lock serializes
concurrent runners on the same database and is released automatically on commit, rollback or disconnect.

Each file must contain exactly one top-level `BEGIN;` and one `COMMIT;` line (plain SQL files stay runnable in psql);
the runner removes them and supplies the transaction itself. PL/pgSQL `BEGIN` (no semicolon) is unaffected.

Usage: python -m backend.researchmind.migrate --db <database name>   (never the 'postgres' maintenance DB)"""
import argparse
import hashlib
import re
from pathlib import Path
import psycopg
from . import settings

MIGRATIONS_DIR = settings.ROOT / "database"
LOCK_KEY = 0x524D4D49  # "RMMI": advisory lock key, scoped to the database
_BEGIN = re.compile(r"(?im)^[ \t]*BEGIN[ \t]*;[ \t]*$")
_COMMIT = re.compile(r"(?im)^[ \t]*COMMIT[ \t]*;[ \t]*$")
_ROLLBACK = re.compile(r"(?im)^[ \t]*ROLLBACK[ \t]*;[ \t]*$")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _body(sql: str, name: str) -> str:
    if len(_BEGIN.findall(sql)) != 1 or len(_COMMIT.findall(sql)) != 1 or _ROLLBACK.search(sql):
        raise ValueError(f"{name}: needs exactly one top-level BEGIN; and COMMIT; and no ROLLBACK;")
    return _COMMIT.sub("", _BEGIN.sub("", sql))


def apply_migrations(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations in filename order; returns the filenames this call applied.
    A failure leaves earlier files applied and recorded, and the failing file fully rolled back."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise RuntimeError("apply_migrations needs a connection with no open transaction")
    done = []
    for path in sorted(directory.glob("[0-9][0-9][0-9]_*.sql")):
        digest = _digest(path)
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            conn.execute("CREATE TABLE IF NOT EXISTS public.rm_migrations (filename text PRIMARY KEY, "
                         "sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
            row = conn.execute("SELECT sha256 FROM public.rm_migrations WHERE filename = %s", (path.name,)).fetchone()
            if row is not None:
                if row[0] != digest:
                    raise RuntimeError(f"{path.name} changed after it was applied; add a new migration instead")
                continue
            conn.execute(_body(path.read_text(encoding="utf-8"), path.name))
            conn.execute("INSERT INTO public.rm_migrations (filename, sha256) VALUES (%s, %s)", (path.name, digest))
        done.append(path.name)
    return done


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    args = ap.parse_args()
    if args.db in ("postgres", "template0", "template1"):
        raise SystemExit("refusing to migrate a maintenance database")
    with psycopg.connect(settings.dsn(args.db), autocommit=True) as conn:
        print("applied:", apply_migrations(conn) or "nothing new")


if __name__ == "__main__":
    main()
