"""Local settings from environment / .env (no secrets in code, no extra dependency)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_env(path: Path = ROOT / ".env") -> None:
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def db_port() -> int:
    return int(os.environ.get("RM_DB_PORT", "5433"))


def dsn(dbname: str = "postgres") -> str:
    """Connection string for the isolated V2.1 database. Refuses the default PostgreSQL port,
    which belongs to other projects on this machine."""
    load_env()
    port = db_port()
    if port == 5432:
        raise RuntimeError("refusing port 5432: V2.1 uses its own database on 5433")
    return (f"host=127.0.0.1 port={port} user={os.environ.get('RM_DB_USER', 'rm_admin')} "
            f"password={os.environ['RM_DB_PASSWORD']} dbname={dbname}")
