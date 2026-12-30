"""Generate the importable n8n workflow for ResearchMind V2.1 daily research. The output is DISABLED ("active": false) and contains no secret: the project-scoped
token lives in an n8n Header Auth credential that you create yourself. Usage: python scripts/build_n8n_workflow.py <project_id> [base_url] [out_file]"""
import json
import sys
import uuid
from pathlib import Path

NAME = "ResearchMind V2.1 daily research"
CREDENTIAL = "ResearchMind V2.1 scheduler (project-scoped)"
# n8n runs in Docker; on Docker Desktop the host's published/loopback services are reached as host.docker.internal (the API must allow that Host name)
DEFAULT_BASE = "http://host.docker.internal:8765"
CRON = "0 7 * * *"
TZ = "Asia/Jerusalem"


def build(project_id: str, base_url: str = DEFAULT_BASE) -> dict:
    pid = str(uuid.UUID(project_id))
    base = f"{base_url.rstrip('/')}/v1/projects/{pid}"
    http = lambda name, method, url, pos, **extra: {
        "parameters": {"method": method, "url": url, "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
                       "options": {"timeout": 30000, "response": {"response": {"fullResponse": True, "neverError": True}}}, **extra},
        "name": name, "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": pos,
        "credentials": {"httpHeaderAuth": {"id": "", "name": CREDENTIAL}}, "retryOnFail": False, "onError": "continueRegularOutput"}
    nodes = [
        {"parameters": {"rule": {"interval": [{"field": "cronExpression", "expression": CRON}]}}, "name": "Daily 07:00 Jerusalem", "type": "n8n-nodes-base.scheduleTrigger",
         "typeVersion": 1.2, "position": [0, 0]},
        http("Check eligibility", "GET", f"{base}/eligibility", [240, 0]),
        {"parameters": {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"}, "combinator": "and", "conditions": [
            {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, "rm-v21-eligible")), "leftValue": "={{ $json.statusCode === 200 && $json.body.eligible === true }}", "rightValue": "",
             "operator": {"type": "boolean", "operation": "true", "singleValue": True}}]}}, "name": "Eligible?", "type": "n8n-nodes-base.if", "typeVersion": 2.2, "position": [480, 0]},
        http("Start run", "POST", f"{base}/runs", [720, -100]),
        {"parameters": {"amount": 5, "unit": "minutes"}, "name": "Wait 5 min", "type": "n8n-nodes-base.wait", "typeVersion": 1.1, "position": [960, -100]},
        http("Check run status", "GET", f"={base}/runs/{{{{ $('Start run').item.json.body.run_id }}}}", [1200, -100]),
        {"parameters": {"assignments": {"assignments": [
            {"id": "a1", "name": "skipped", "value": True, "type": "boolean"},
            {"id": "a2", "name": "reason_code", "value": "={{ $json.body.reason_code ?? 'eligibility_unavailable' }}", "type": "string"},
            {"id": "a3", "name": "reason", "value": "={{ $json.body.reason ?? ('HTTP ' + $json.statusCode) }}", "type": "string"}]}},
         "name": "Skipped (not eligible)", "type": "n8n-nodes-base.set", "typeVersion": 3.4, "position": [720, 100]},
    ]
    link = lambda *names: {"main": [[{"node": n, "type": "main", "index": 0} for n in names]]}
    connections = {
        "Daily 07:00 Jerusalem": link("Check eligibility"), "Check eligibility": link("Eligible?"),
        "Eligible?": {"main": [[{"node": "Start run", "type": "main", "index": 0}], [{"node": "Skipped (not eligible)", "type": "main", "index": 0}]]},
        "Start run": link("Wait 5 min"), "Wait 5 min": link("Check run status")}
    return {"name": NAME, "nodes": nodes, "connections": connections, "active": False,
            "settings": {"timezone": TZ, "executionOrder": "v1", "saveDataSuccessExecution": "all"},
            "meta": {"note": "DISABLED by design. Needs the Header Auth credential named '" + CREDENTIAL + "' (a project-scoped token). Enable only after explicit approval."},
            "tags": []}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    out = Path(sys.argv[3] if len(sys.argv) > 3 else Path(__file__).resolve().parents[1] / "n8n" / "researchmind_v21_daily.workflow.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else DEFAULT_BASE), indent=2) + "\n", encoding="utf-8")
    print("wrote", out)
