"""Read the LOCAL TEST mailbox (.mailbox/): messages the API wrote instead of sending. Nothing here was delivered anywhere.
  python scripts/dev_mailbox.py            # newest first
  python scripts/dev_mailbox.py --clear    # delete them
The messages hold one-time links: treat the folder like a password file (it is git-ignored)."""
import argparse
import json
import os
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.researchmind import settings  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--clear", action="store_true")
a = ap.parse_args()
settings.load_env()
box = Path(os.environ.get("RM_MAILBOX_DIR") or ROOT / ".mailbox")
files = sorted(box.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if box.exists() else []
if a.clear:
    for f in files:
        f.unlink()
    print(f"removed {len(files)} message(s)")
else:
    print(f"{len(files)} SIMULATED message(s) in {box} (none were sent)\n")
    for f in files:
        m = json.loads(f.read_text(encoding="utf-8"))
        print(f"--- {m['purpose']} to {m['to']}: {m['subject']}\n{m['text']}")
