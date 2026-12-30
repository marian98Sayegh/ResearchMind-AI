"""Move the pre-account projects (owner 'owner') to a verified account. DRY RUN unless --apply AND the exact phrase is typed.

  python scripts/claim_owner.py --email you@example.test                       # show what would move, change nothing
  python scripts/claim_owner.py --email you@example.test --apply               # asks you to type the confirmation phrase

Take a database backup first (the script reminds you). With --update-env it also rewrites .env so the project-scoped n8n scheduler token and the
administrator list name the account instead of 'owner' (the token hash, and therefore the credential stored in n8n, does not change); a copy of the
old .env is kept as .env.before-claim. Restart the API afterwards so it reads the new .env."""
import argparse
import os
import re
import shutil
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.researchmind import settings  # noqa: E402
from backend.researchmind.claim import ClaimRefused, claim_owner  # noqa: E402


def update_env(path: Path, legacy: str, uid: str) -> list[str]:
    shutil.copy2(path, path.with_name(path.name + ".before-claim"))
    out, changed = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k == "RM_API_SCHEDULER_TOKENS":  # owner:hash:project[:expiry],... -> only entries owned by the legacy user
            v2 = ",".join((uid + e[len(legacy):]) if e.startswith(legacy + ":") else e for e in v.split(","))
        elif k == "RM_API_ADMIN_USERS":
            v2 = ",".join(uid if x.strip() == legacy else x.strip() for x in v.split(",") if x.strip())
        else:
            out.append(line)
            continue
        if v2 != v:
            changed.append(k)
        out.append(f"{k}={v2}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--email", required=True)
    ap.add_argument("--legacy-owner", default="owner")
    ap.add_argument("--db", default=os.environ.get("RM_DB_NAME", "researchmind_v21"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--update-env", action="store_true")
    a = ap.parse_args()
    dsn = settings.dsn(a.db)
    try:
        plan = claim_owner(dsn, legacy_owner=a.legacy_owner, email=a.email)
    except ClaimRefused as e:
        print("refused:", e)
        return 2
    print(f"{len(plan['projects'])} project(s) owned by {a.legacy_owner!r} would move to account {plan['target_user_id']}:")
    for p in plan["projects"]:
        print("  -", p["project_id"], p["title"])
    if not a.apply:
        print("dry run: nothing changed. Re-run with --apply to move them.")
        return 0
    print("Back up the database first (docker exec ... pg_dump), then type this phrase exactly to proceed:\n  " + plan["confirmation_phrase"])
    typed = input("> ").strip()
    try:
        done = claim_owner(dsn, legacy_owner=a.legacy_owner, email=a.email, apply=True, confirm=typed)
    except ClaimRefused as e:
        print("refused:", e)
        return 2
    print(f"moved {len(done['projects'])} project(s); {done['idempotency_rows_moved']} idempotency row(s) re-pointed.")
    if a.update_env:
        env = settings.ROOT / ".env"
        print("updated in .env:", update_env(env, a.legacy_owner, done["target_user_id"]) or "nothing", "(old file kept as .env.before-claim)")
    else:
        print("Next: replace the user id", a.legacy_owner, "with", done["target_user_id"], "in RM_API_SCHEDULER_TOKENS and RM_API_ADMIN_USERS (or rerun with --update-env), then restart the API.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
