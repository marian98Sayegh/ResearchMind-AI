"""Write docs/openapi.json (the API contract for the dashboard and n8n). No database or network is touched."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.researchmind.api import openapi_schema  # noqa: E402

(ROOT / "docs" / "openapi.json").write_text(json.dumps(openapi_schema(), indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
print("wrote docs/openapi.json")
