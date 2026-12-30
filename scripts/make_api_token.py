"""Print a new API token ONCE and the hash line to put in .env as RM_API_TOKEN_HASHES. Only the hash is ever stored; nothing is written to disk."""
import secrets
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.researchmind.api import token_hash  # noqa: E402

user = sys.argv[1] if len(sys.argv) > 1 else "owner"
token = secrets.token_urlsafe(32)
print(f"token (shown once, keep it secret): {token}")
print(f"RM_API_TOKEN_HASHES={user}:{token_hash(token)}")
