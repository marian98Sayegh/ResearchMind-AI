"""Static checks of the deployment files (no network, no secrets, no extra dependency): render.yaml and frontend/vercel.json keep the safety settings and hold no credential.
Run with --strict before going live to also fail while vercel.json still holds the placeholder API host."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
bad = []
render = (ROOT / "render.yaml").read_text(encoding="utf-8")
keys = dict(re.findall(r"\{\s*key:\s*([A-Z0-9_]+)\s*,\s*(value:\s*\S+|sync:\s*false)\s*\}", render))
for line in (l for l in render.splitlines() if "key:" in l):
    if "value:" in line and "sync:" in line:
        bad.append("render.yaml: a variable has both a value and sync:false")
for must, want in (("runtime", "docker"), ("healthCheckPath", "/healthz"), ("autoDeployTrigger", "off")):
    if not re.search(rf"^\s*{must}:\s*{re.escape(want)}\b", render, re.M):
        bad.append(f"render.yaml: {must} must be {want}")
for must in ("DATABASE_URL", "RM_BREVO_API_KEY", "RM_PUBLIC_APP_URL", "RM_API_ALLOWED_HOSTS", "RM_API_CORS_ORIGINS"):
    if keys.get(must) != "sync: false":
        bad.append(f"render.yaml: {must} must be sync:false (asked for in the dashboard, never stored here)")
for k, want in (("RM_DEPLOY_MODE", "public_demo"), ("RM_MAIL_MODE", "brevo_api"), ("RM_BEHIND_TLS_PROXY", '"1"')):
    if keys.get(k) != f"value: {want}":
        bad.append(f"render.yaml: {k} must be {want}")
for k in keys:
    if re.search(r"(ANTHROPIC|OPENAI|TOKEN|SCHEDULER|ADMIN)", k):
        bad.append(f"render.yaml: {k} must not be configured for the public demo")
vercel_text = (ROOT / "frontend" / "vercel.json").read_text(encoding="utf-8")
vercel = json.loads(vercel_text)
rw = vercel.get("rewrites", [])
if not rw or not rw[0]["source"].startswith("/v1/") or not rw[0]["destination"].startswith("https://"):
    bad.append("vercel.json: a /v1/* rewrite to an https destination is required")
if vercel.get("build", {}).get("env", {}).get("VITE_SAME_ORIGIN") != "1":
    bad.append("vercel.json: VITE_SAME_ORIGIN=1 is required")
blob = render + vercel_text
if re.search(r"postgres(ql)?://[^\s:@]+:[^\s@]+@", blob) or re.search(r"sk-[A-Za-z0-9_-]{20,}", blob):
    bad.append("a credential-looking string is present in a deployment file")
if "--strict" in sys.argv and "REPLACE-WITH" in blob:
    bad.append("vercel.json still holds the placeholder API host")
print("\n".join(bad) or "deployment files OK")
sys.exit(1 if bad else 0)
