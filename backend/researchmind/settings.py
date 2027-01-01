"""Local settings from environment / .env (no secrets in code, no extra dependency)."""
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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


_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SSL_OK = {"require", "verify-ca", "verify-full"}


def hosted_dsn(url: str) -> str:
    """Validate a hosted-database URL (DATABASE_URL). A non-loopback host must use TLS: sslmode defaults to
    'require' and a weaker mode ('disable', 'allow', 'prefer') is refused. Loopback hosts keep the local 5432 guard.
    Only a URL is accepted; the password stays inside it and is never logged or echoed by this module."""
    parts = urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres") or not parts.hostname or not parts.path.strip("/"):
        raise RuntimeError("DATABASE_URL must look like postgresql://user:password@host/dbname")
    query = dict(parse_qsl(parts.query))
    if parts.hostname in _LOOPBACK:
        if (parts.port or 5432) == 5432:
            raise RuntimeError("refusing port 5432: V2.1 uses its own database")
    else:
        mode = query.get("sslmode", "require")
        if mode not in _SSL_OK:
            raise RuntimeError("DATABASE_URL: a remote database needs sslmode=require (or verify-ca / verify-full)")
        query["sslmode"] = mode
    from psycopg.conninfo import conninfo_to_dict, make_conninfo  # key=value form, so callers can append options safely
    return make_conninfo(**conninfo_to_dict(urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))))


def dsn(dbname: str = "postgres") -> str:
    """Connection string for the isolated V2.1 database. Refuses the default PostgreSQL port,
    which belongs to other projects on this machine. When DATABASE_URL is set (hosted deployment) it wins:
    the database name comes from the URL and `dbname` is ignored."""
    load_env()
    if (url := os.environ.get("DATABASE_URL", "").strip()):
        return hosted_dsn(url)
    port = db_port()
    if port == 5432:
        raise RuntimeError("refusing port 5432: V2.1 uses its own database on 5433")
    return (f"host=127.0.0.1 port={port} user={os.environ.get('RM_DB_USER', 'rm_admin')} "
            f"password={os.environ['RM_DB_PASSWORD']} dbname={dbname}")
