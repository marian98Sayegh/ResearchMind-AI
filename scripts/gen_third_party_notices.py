"""Regenerate THIRD_PARTY_NOTICES.md from the pinned Python lock file (run it with a virtualenv that has requirements-dev.lock installed) and
frontend/package-lock.json. The dependencies are NOT redistributed in this repository; they are installed from their own registries under their own licenses."""
import json
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def py_license(name: str) -> str:
    m = metadata.metadata(name)
    expr = m.get("License-Expression")
    if expr:
        return expr
    lic = (m.get("License") or "").strip()
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    cls = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(cls) or "see package metadata"


def python_rows() -> list[tuple[str, str, str, str]]:
    runtime = {re.split(r"[=<>\[]", l)[0].lower() for l in (ROOT / "requirements.lock").read_text().splitlines() if l and not l.startswith("#")}
    rows = []
    for line in (ROOT / "requirements-dev.lock").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, ver = line.split("==")
        rows.append((name, ver, py_license(name), "runtime" if name.lower() in runtime else "development/test"))
    return sorted(rows, key=lambda r: r[0].lower())


def npm_rows() -> list[tuple[str, str, str, str]]:
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    rows = []
    for path, p in lock["packages"].items():
        if not path:
            continue
        name = path.split("node_modules/")[-1]
        lic = p.get("license")
        lic = lic if isinstance(lic, str) else json.dumps(lic) if lic else "see package"
        rows.append((name, p.get("version", ""), lic, "development/build" if p.get("dev") else "runtime (bundled into the dashboard)"))
    return sorted(set(rows), key=lambda r: r[0].lower())


def table(rows) -> str:
    return "| Package | Version | License | Used as |\n|---|---|---|---|\n" + "\n".join(f"| {n} | {v} | {l} | {u} |" for n, v, l, u in rows)


def main() -> None:
    py, js = python_rows(), npm_rows()
    text = f"""# Third-party notices

The original material in this repository is © 2026 Marian Sayegh, all rights reserved (see `LICENSE`). That notice does **not** cover third-party software.
No third-party source code is copied into this repository: the packages below are installed from their own registries (PyPI, npm, Docker Hub) by the
pinned lock files, and each remains under its own license and copyright, which you must follow if you install or redistribute it. This list is generated from the
lock files by `scripts/gen_third_party_notices.py`; the package metadata is the authority for the exact license text.

## Services and tools used (not redistributed)
| Component | License | Used for |
|---|---|---|
| PostgreSQL 16 (`pgvector/pgvector` image) and the pgvector extension | PostgreSQL License | database |
| n8n | Sustainable Use License (fair-code) | optional daily scheduling, run separately by the user |
| Ollama and the local models you choose | per Ollama / per model license | optional local inference, run separately by the user |
| OpenAlex, arXiv | open metadata services; their terms of use apply | free paper search (queried at run time; no records are included here) |
| gitleaks, actionlint | MIT | secret scan and CI linting (run from their own container images) |
| Mermaid (rendered by GitHub) | MIT | architecture diagrams |

## Notes on weak-copyleft dependencies
`psycopg` and `psycopg-binary` (LGPL-3.0) and `certifi` (MPL-2.0) are used unmodified, as separately installed packages; this project's own code is not derived from them and their licenses do not extend to it. Anyone redistributing a build that includes them must comply with those licenses (for LGPL: provide the license text and allow replacing the library).

## Python packages ({len(py)})
{table(py)}

## npm packages ({len(js)})
{table(js)}
"""
    (ROOT / "THIRD_PARTY_NOTICES.md").write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote THIRD_PARTY_NOTICES.md: {len(py)} Python, {len(js)} npm packages")


if __name__ == "__main__":
    sys.exit(main())
