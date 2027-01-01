"""Hosted public-demo server entry point (Render, Fly, any container host that terminates TLS in front of this process).
Binds 0.0.0.0:$PORT because the host's proxy is the only thing that can reach it; refuses to start unless the public-demo safety settings are present
(see backend/researchmind/cloud.py and docs/DEPLOYMENT.md). Research execution is disabled at the Controller. Logs method, path and status only."""
import logging
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn  # noqa: E402
from backend.researchmind.cloud import build_cloud_app  # noqa: E402
from backend.researchmind.security import ConfigError  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
try:
    app = build_cloud_app(os.environ)
except (ConfigError, ValueError, RuntimeError) as e:
    sys.exit(f"refusing to start: {e}")  # the message names a setting, never a value
port = int(os.environ.get("PORT", "10000"))
# proxy_headers off: client addresses come from X-Forwarded-For via RM_TRUST_PROXY_HOPS (right-to-left), never from a value the visitor chose.
uvicorn.run(app, host="0.0.0.0", port=port, access_log=False, server_header=False, proxy_headers=False)  # noqa: S104  (container port behind the host's TLS proxy)
