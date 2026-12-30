"""Cross-platform setup (Windows, macOS, Linux). Idempotent; never overwrites an existing .env and never touches an existing database.

  python scripts/bootstrap.py                 # .venv + pinned Python deps + npm ci + a .env with a freshly generated DB password
  python scripts/bootstrap.py --start-db      # also: docker compose up the PostgreSQL container, then create/migrate the dev database
  python scripts/bootstrap.py --runtime-only  # runtime dependencies only (no pytest)      --skip-frontend / --check / --relock

Supported: Python 3.13, Node 22+, Docker with Compose v2 (for PostgreSQL). Nothing here makes a network call except pip/npm installs and the Docker image pull."""
import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
VENV = ROOT / ".venv"
PY_MIN, NODE_MIN = (3, 13), 22


def run(cmd, **kw):
    print("  $", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def venv_python(venv: Path = VENV) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def node_major() -> int | None:
    node = shutil.which("node")
    if not node:
        return None
    m = re.match(r"v(\d+)", subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip())
    return int(m.group(1)) if m else None


def check(frontend: bool) -> list[str]:
    problems = []
    if sys.version_info[:2] < PY_MIN:
        problems.append(f"Python {PY_MIN[0]}.{PY_MIN[1]}+ is required (this is {sys.version.split()[0]})")
    if frontend:
        n = node_major()
        if n is None or n < NODE_MIN:
            problems.append(f"Node {NODE_MIN}+ is required ({'not found' if n is None else f'found {n}'})")
        if not shutil.which("npm"):
            problems.append("npm was not found")
    return problems


def make_env(db_port: int) -> str:
    target, example = ROOT / ".env", ROOT / ".env.example"
    if target.exists():
        return ".env exists: left untouched"
    text = example.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^RM_DB_PASSWORD=.*$", lambda _: "RM_DB_PASSWORD=" + secrets.token_urlsafe(32), text)  # random, written only to .env, never printed
    text = re.sub(r"(?m)^RM_DB_PORT=.*$", f"RM_DB_PORT={db_port}", text)
    target.write_text(text, encoding="utf-8")
    return ".env created with a generated database password (not shown)"


def relock() -> None:
    """Regenerate requirements.lock / requirements-dev.lock from the loose requirement files in throw-away virtual environments."""
    for loose, lock in (("requirements.txt", "requirements.lock"), ("requirements-dev.txt", "requirements-dev.lock")):
        with tempfile.TemporaryDirectory() as tmp:
            v = Path(tmp) / "v"
            run([sys.executable, "-m", "venv", v])
            py = venv_python(v)
            run([py, "-m", "pip", "install", "-q", "--upgrade", "pip"])
            run([py, "-m", "pip", "install", "-q", "-r", ROOT / loose])
            frozen = subprocess.run([py, "-m", "pip", "freeze"], capture_output=True, text=True, check=True).stdout
        head = f"# Pinned {'runtime' if 'dev' not in loose else 'dev/test'} dependencies (generated from {loose}). Regenerate with: python scripts/bootstrap.py --relock. Do not edit by hand.\n"
        (ROOT / lock).write_text(head + frozen.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
        print(f"wrote {lock}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only verify the toolchain")
    ap.add_argument("--runtime-only", action="store_true")
    ap.add_argument("--skip-frontend", action="store_true")
    ap.add_argument("--start-db", action="store_true", help="docker compose up -d --wait db, then scripts/setup_dev_db.py")
    ap.add_argument("--db-port", type=int, default=5433, help="used only when a new .env is created (5432 is refused)")
    ap.add_argument("--relock", action="store_true", help="regenerate the pinned lock files")
    a = ap.parse_args()
    if problems := check(not a.skip_frontend):
        print("\n".join("problem: " + p for p in problems))
        return 1
    print("toolchain ok: Python", sys.version.split()[0], "| Node", node_major() or "-")
    if a.check:
        return 0
    if a.relock:
        relock()
        return 0
    if not VENV.exists():
        run([sys.executable, "-m", "venv", VENV])
    lock = "requirements.lock" if a.runtime_only else "requirements-dev.lock"
    run([venv_python(), "-m", "pip", "install", "-q", "--require-virtualenv", "-r", ROOT / lock])
    if not a.skip_frontend:
        run([shutil.which("npm"), "ci"], cwd=FRONTEND)
    print(make_env(a.db_port))
    if a.start_db:
        if not shutil.which("docker"):
            print("problem: docker was not found; start any PostgreSQL 16 with pgvector on the port in .env instead")
            return 1
        run(["docker", "compose", "up", "-d", "--wait", "db"], cwd=ROOT)
        run([venv_python(), ROOT / "scripts" / "setup_dev_db.py"])
    print("\nNext: see docs/INSTALL.md (start the two APIs and the dashboard; register at http://localhost:5173/#/register).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
