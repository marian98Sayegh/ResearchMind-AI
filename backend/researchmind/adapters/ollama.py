"""Local inference through Ollama, as a ModelTransport (so LLMProvider, the pipeline and the controller are reused unchanged).
Loopback only, no fallback of any kind: if the local server or model is unavailable the call fails and the task retries within
its normal limit. Nothing here can reach a paid API, and there is deliberately no model-download code: models are only LISTED."""
import json
import urllib.error
import urllib.parse
import urllib.request
from ..ports import ProviderRejected, TransportReply

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class LocalModelMissing(Exception):
    """The configured model is not installed. The message lists what is; nothing is downloaded automatically."""


def _urllib_post(url: str, body: dict, timeout: float) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {}


def _urllib_get(url: str, timeout: float) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {}


class OllamaTransport:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", *, num_ctx: int = 8192, temperature: float = 0.0, seed: int = 0,
                 timeout: float = 900.0, post=None, get=None):
        u = urllib.parse.urlsplit(base_url)
        if u.scheme != "http" or u.hostname not in LOOPBACK:
            raise ValueError(f"local inference only: {base_url} is not a loopback http URL")
        self.base, self.num_ctx, self.temperature, self.seed, self.timeout = base_url.rstrip("/"), num_ctx, temperature, seed, timeout
        self._post, self._get = post or _urllib_post, get or _urllib_get

    def installed_models(self) -> list[str]:
        try:
            status, data = self._get(self.base + "/api/tags", 10.0)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderRejected("local Ollama server is not reachable") from e
        if status != 200:
            raise ProviderRejected(f"Ollama /api/tags returned HTTP {status}")
        return sorted(m["name"] for m in data.get("models", []))

    def ensure_installed(self, model: str) -> None:
        have = self.installed_models()
        if model not in have:
            raise LocalModelMissing(f"model {model!r} is not installed locally; installed: {have or 'none'}. Nothing was downloaded.")

    def complete(self, *, model: str, system: str, user: str, max_tokens: int, schema: dict | None = None) -> TransportReply:
        # Structured output: Ollama constrains decoding to the JSON Schema, so required fields cannot be omitted (plain "json" mode only
        # guarantees syntactically valid JSON, which is how a missing `uncertainty` field slipped through).
        body = {"model": model, "stream": False, "format": schema or "json",
                "options": {"num_predict": max_tokens, "temperature": self.temperature, "num_ctx": self.num_ctx, "seed": self.seed},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        try:
            status, data = self._post(self.base + "/api/chat", body, self.timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderRejected("local Ollama server is not reachable") from e  # free: retried locally, never rerouted
        if status != 200 or "message" not in data:
            raise ProviderRejected(f"Ollama returned HTTP {status}")
        prompt_tokens = data.get("prompt_eval_count")
        if prompt_tokens is not None and prompt_tokens >= self.num_ctx - 1:  # Ollama silently truncates over-long prompts
            raise ProviderRejected("prompt reached the local context limit; output would be untrustworthy")
        ms = int(data["total_duration"] / 1e6) if data.get("total_duration") else None
        return TransportReply(data["message"].get("content", ""), prompt_tokens, data.get("eval_count"), ms, data.get("done_reason"))
