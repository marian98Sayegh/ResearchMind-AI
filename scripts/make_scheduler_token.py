"""Print a new PROJECT-SCOPED scheduler token ONCE, plus the line to add to .env as RM_API_SCHEDULER_TOKENS (comma-separate several). Only the hash is ever
stored; nothing is written to disk. The token acts as <owner> for ONE project and may only check eligibility, start that project's scheduled run and read
its runs. Put the token in an n8n 'Header Auth' credential (name Authorization, value 'Bearer <token>'), never in workflow JSON.
Usage: python scripts/make_scheduler_token.py <owner_user> <project_id> [expiry YYYY-MM-DD]"""
import secrets
import sys
import uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.researchmind.api import token_hash  # noqa: E402

if len(sys.argv) not in (3, 4):
    sys.exit(__doc__)
owner, pid = sys.argv[1], str(uuid.UUID(sys.argv[2]))
token = secrets.token_urlsafe(32)
print(f"token (shown once, keep it secret): {token}")
print(f"RM_API_SCHEDULER_TOKENS={owner}:{token_hash(token)}:{pid}" + (f":{sys.argv[3]}" if len(sys.argv) == 4 else ""))
