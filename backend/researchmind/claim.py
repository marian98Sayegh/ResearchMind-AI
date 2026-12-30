"""Stage 18 owner migration: move the projects that existed before accounts (owner_id 'owner', reached with a bearer token) to a verified account.

Nothing here runs by itself. It is invoked only through scripts/claim_owner.py, defaults to a dry run, and a real move needs (1) an ACTIVE account,
which means its mailbox was actually verified, and (2) the exact confirmation phrase typed by a person. The move is ONE transaction that changes
only projects.owner_id and the idempotency rows of that legacy user; audit columns that recorded who approved something ('owner') keep that
historical label. The run history, reports, claims and budgets are untouched: they belong to the project, not to the owner string."""
from __future__ import annotations
from psycopg.types.json import Jsonb
from .accounts import normalize_email
from .repository import connect


class ClaimRefused(Exception):
    pass


def phrase(legacy: str, email: str, n: int) -> str:
    return f"MOVE {n} PROJECT(S) FROM {legacy} TO {normalize_email(email).lower()}"


def claim_owner(dsn: str, *, legacy_owner: str, email: str, apply: bool = False, confirm: str | None = None) -> dict:
    email = normalize_email(email)
    conn = connect(dsn)
    try:
        with conn.transaction():
            u = conn.execute("SELECT user_id, status FROM users WHERE email_key = lower(%s)", (email,)).fetchone()
            if u is None or u["status"] != "active":
                raise ClaimRefused("the target account must exist and be ACTIVE (its mailbox verified); register and verify it first")
            uid = str(u["user_id"])
            if legacy_owner == uid:
                raise ClaimRefused("the legacy owner and the target are the same")
            rows = conn.execute("SELECT project_id, title FROM projects WHERE owner_id = %s ORDER BY created_at FOR UPDATE", (legacy_owner,)).fetchall()
            plan = {"legacy_owner": legacy_owner, "target_user_id": uid, "projects": [{"project_id": str(r["project_id"]), "title": r["title"]} for r in rows],
                    "confirmation_phrase": phrase(legacy_owner, email, len(rows)), "applied": False}
            if not apply:
                return plan
            if not rows:
                raise ClaimRefused("nothing to move: no project is owned by that legacy owner")
            if confirm != plan["confirmation_phrase"]:
                raise ClaimRefused("the confirmation phrase does not match; nothing was changed")
            conn.execute("UPDATE projects SET owner_id = %s WHERE owner_id = %s", (uid, legacy_owner))
            moved = conn.execute("UPDATE api_idempotency SET user_id = %s WHERE user_id = %s AND NOT EXISTS "
                                 "(SELECT 1 FROM api_idempotency x WHERE x.user_id = %s AND x.idem_key = api_idempotency.idem_key)", (uid, legacy_owner, uid)).rowcount
            conn.execute("INSERT INTO auth_events (user_id, kind, detail) VALUES (%s, 'owner_claimed', %s)", (u["user_id"], Jsonb({"legacy_owner": legacy_owner, "projects": len(rows), "idempotency_rows": moved})))
            return {**plan, "applied": True, "idempotency_rows_moved": moved}
    finally:
        conn.close()
