"""Stage 14: configurable Local / Cloud / Hybrid model routing.

Guarantees, in code:
  * Local (Ollama, $0) is the default for every agent. A project has no paid routing unless its owner approved one.
  * Each model-backed agent (analysis, verification, synthesis) has its own provider and model. Code-only agents never call a model.
  * A paid provider needs: operator-entered prices (never guessed), a plan budget > 0, the owner's explicit confirmation of paid use AND of the
    budget figure, a stored API key, and one paid call at a time. The budget ceiling in the database still bounds spending.
  * No fallback, ever: a failing provider fails or retries THAT provider; nothing switches to another one, paid or free.
  * Keys live only in the backend's secret store. They are never in the database, a response, a log line or an error message."""
import json
import math
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .adapters.llm import LLMProvider, Prices
from .contracts import Plan
from .errors import ProviderKeyMissing, RoutingNotApproved, RoutingRefused  # noqa: F401
from .local import FREE, FREE_SOURCES, LocalRefused, assert_local_plan
from .pipeline import ModelAgents, Pipeline

PROVIDERS: dict[str, str] = {"ollama": "local", "anthropic": "paid"}  # name -> kind. Adding a provider means adding a transport here, deliberately.
MODEL_ID = re.compile(r"[A-Za-z0-9._:/-]{3,80}")
KEY_FORMAT = re.compile(r"[A-Za-z0-9._\-]{16,512}")
ROOT = Path(__file__).resolve().parents[2]
DISCLOSURES = [
    "Local (Ollama) is the default for every agent and costs $0. Nothing is paid unless you assign a paid provider AND approve it here.",
    "Paid use needs a plan budget above $0, your confirmation of that exact budget, and a stored provider key. The database budget ceiling still caps spending.",
    "There is no automatic fallback. If a provider fails, that agent's task retries or fails on the same provider; ResearchMind never switches to another one.",
    "Prices are the ones you enter; ResearchMind does not look them up. Cached results are reused per agent and model, so unchanged papers cost nothing again.",
    "API keys are stored on the backend only and are never shown again after you save them.",
]


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["ollama", "anthropic"]
    model_id: str
    price_in_microusd_per_mtok: int = Field(default=0, ge=0, le=10**9)
    price_out_microusd_per_mtok: int = Field(default=0, ge=0, le=10**9)
    max_output_tokens: int = Field(default=1500, ge=256, le=128_000)

    @model_validator(mode="after")
    def _ok(self):
        if not MODEL_ID.fullmatch(self.model_id):
            raise ValueError("model_id must be an exact model id (letters, digits, . _ : / -), no spaces")
        paid = PROVIDERS[self.provider] == "paid"
        if paid and not (self.price_in_microusd_per_mtok > 0 and self.price_out_microusd_per_mtok > 0):
            raise ValueError("a paid provider needs both prices (micro-USD per million tokens); they are never guessed")
        if not paid and (self.price_in_microusd_per_mtok or self.price_out_microusd_per_mtok):
            raise ValueError("local models are free: prices must be 0")
        return self

    @property
    def paid(self) -> bool:
        return PROVIDERS[self.provider] == "paid"

    def prices(self) -> Prices:
        return Prices(self.price_in_microusd_per_mtok, self.price_out_microusd_per_mtok)

    def per_call_microusd(self, input_tokens: int = 8000) -> int:
        """Worst case for ONE call: input at the size the provider refuses to exceed, output at the full cap."""
        if not self.paid:
            return 0
        return math.ceil((input_tokens * self.price_in_microusd_per_mtok + self.max_output_tokens * self.price_out_microusd_per_mtok) / 1_000_000)


class RoutingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["local", "cloud", "hybrid"]
    assignments: dict[str, Assignment]

    @model_validator(mode="after")
    def _ok(self):
        if set(self.assignments) != set(ModelAgents):
            raise ValueError(f"assign exactly these agents: {', '.join(ModelAgents)}")
        paid = [a.paid for a in self.assignments.values()]
        want = {"local": not any(paid), "cloud": all(paid), "hybrid": any(paid) and not all(paid)}[self.mode]
        if not want:
            raise ValueError(f"the assignments do not match mode '{self.mode}' (local = all Ollama, cloud = all paid, hybrid = a mix)")
        return self

    @property
    def paid(self) -> bool:
        return any(a.paid for a in self.assignments.values())

    @property
    def paid_providers(self) -> list[str]:
        return sorted({a.provider for a in self.assignments.values() if a.paid})


def default_config(env=os.environ) -> RoutingConfig:
    m = Assignment(provider="ollama", model_id=env.get("RM_LOCAL_MODEL", "qwen2.5:7b"))
    return RoutingConfig(mode="local", assignments={a: m for a in ModelAgents})


def assert_routed_plan(plan: Plan, cfg: RoutingConfig) -> None:
    """Checked before any source or provider is touched, on top of the database ceiling."""
    if not cfg.paid:
        return assert_local_plan(plan)
    if plan.budget_microusd <= 0:
        raise RoutingRefused("paid routing needs a plan budget above 0")
    if plan.max_concurrency != 1:
        raise RoutingRefused("paid routing needs max_concurrency 1: one paid call in flight at a time")
    if not set(plan.approved_sources) <= FREE_SOURCES:
        raise LocalRefused(f"free literature sources only: {sorted(FREE_SOURCES)}")
    worst = max(a.per_call_microusd() for a in cfg.assignments.values())
    if worst > plan.budget_microusd:
        raise RoutingRefused(f"the plan budget {plan.budget_microusd} cannot cover even one call's reservation ({worst})")


# ------------------------------------------------------------------------------------------------------------ secrets
class SecretStore:
    """Provider API keys, on the backend's disk only: a git-ignored file outside the database, owner-only permissions (0600; on Windows the
    inherited ACL is replaced by the current user's). A key can be replaced or removed but never read back through any API. For real
    deployments use an OS or cloud secret manager behind this same interface; this is the local-development store."""

    def __init__(self, path: Path | str | None = None, env=os.environ):
        self.path = Path(path or env.get("RM_SECRETS_FILE") or ROOT / ".secrets" / "provider_keys.json")
        self.env, self._lock = env, threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    # Keys live in one of two places: the shared/global slot (the server's own keys: the legacy file entries and RM_KEY_* variables) or a per-user
    # slot under "users". An account user only ever sees and uses their own slot; the shared slot belongs to configured administrators.
    def _own(self, data: dict, owner: str | None) -> dict:
        users = data.get("users")
        return (users.get(owner) or {}) if owner and isinstance(users, dict) else {}

    def source(self, provider: str, owner: str | None = None, shared: bool = True) -> str | None:
        if provider not in PROVIDERS:
            return None
        data = self._load()
        if provider in self._own(data, owner):
            return "stored"
        if owner is not None and not shared:
            return None
        if isinstance(data.get(provider), str):
            return "stored"
        return "environment" if self.env.get(f"RM_KEY_{provider.upper()}") else None

    def has(self, provider: str, owner: str | None = None, shared: bool = True) -> bool:
        return self.source(provider, owner, shared) is not None

    def get(self, provider: str, owner: str | None = None, shared: bool = True) -> str | None:
        """Backend use only (building a transport)."""
        if provider not in PROVIDERS:
            return None
        data = self._load()
        own = self._own(data, owner).get(provider)
        if own or (owner is not None and not shared):
            return own or None
        return data.get(provider) if isinstance(data.get(provider), str) else (self.env.get(f"RM_KEY_{provider.upper()}") or None)

    def _write(self, data: dict) -> None:
        fresh = not self.path.parent.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if fresh:
            self._restrict(self.path.parent)  # files created inside inherit owner-only
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self._restrict(tmp)
        os.replace(tmp, self.path)

    def put(self, provider: str, key: str, owner: str | None = None) -> None:
        if PROVIDERS.get(provider) != "paid":
            raise ValueError("only paid providers take a key")
        if not KEY_FORMAT.fullmatch(key):
            raise ValueError("that does not look like an API key")
        with self._lock:
            data = self._load()
            if owner:
                data.setdefault("users", {}).setdefault(owner, {})[provider] = key
            else:
                data[provider] = key
            self._write(data)

    def delete(self, provider: str, owner: str | None = None) -> bool:
        with self._lock:
            data = self._load()
            slot = data.get("users", {}).get(owner) if owner else data
            if not isinstance(slot, dict) or not isinstance(slot.get(provider), str):
                return False
            del slot[provider]
            self._write(data)
            return True

    def scope(self, owner: str, *, shared: bool, own_writes: bool) -> "KeyScope":
        return KeyScope(self, owner, shared, own_writes)

    @staticmethod
    def _restrict(path: Path) -> None:
        """Windows: replace the ACL with ONE entry, the current user (full control), and drop SYSTEM, Administrators, Users, Everyone and
        Authenticated Users. (On POSIX the 0600 mode at creation is the restriction.) Best effort; permissions_ok() verifies the result."""
        if os.name != "nt":
            return
        me = SecretStore._me()
        flags = "(OI)(CI)(F)" if Path(path).is_dir() else "(F)"
        try:
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{me}:{flags}"], capture_output=True, timeout=15, check=False)
            subprocess.run(["icacls", str(path), "/remove:g", "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545", "*S-1-1-0", "*S-1-5-11"],
                           capture_output=True, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    @staticmethod
    def _me() -> str:
        """The current user as a SID (names can contain characters icacls prints badly)."""
        try:
            out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=15, check=False).stdout
            sid = out.strip().split(",")[-1].strip('"')
            if sid.startswith("S-1-"):
                return "*" + sid
        except (OSError, subprocess.SubprocessError):
            pass
        return os.environ.get("USERNAME", "")

    def permissions_ok(self) -> bool:
        """True when only the current user can open the key file (Windows: exactly one ACL entry, that user; POSIX: no group/other bits)."""
        if not self.path.exists():
            return True
        if os.name != "nt":
            return self.path.stat().st_mode & 0o077 == 0
        out = subprocess.run(["icacls", str(self.path)], capture_output=True, text=True, timeout=15, check=False).stdout
        entries = [ln for ln in out.splitlines() if re.search(r":\(.*[A-Z]\)", ln) or "(F)" in ln or "(R)" in ln or "(M)" in ln or "(RX)" in ln]
        me = subprocess.run(["whoami"], capture_output=True, text=True, timeout=15, check=False).stdout.strip().split("\\")[-1]
        return len(entries) == 1 and me.lower() in entries[0].lower()


class KeyScope:
    """One caller's view of the key store: their own keys, plus the shared server keys only if they are an administrator. The same has/get/source/put/
    delete interface as SecretStore, so the pipeline builder cannot tell the difference and cannot reach another user's key."""

    def __init__(self, store: SecretStore, owner: str, shared: bool, own_writes: bool):
        self.store, self.owner, self.shared, self.own_writes = store, owner, shared, own_writes

    def source(self, provider: str):
        return self.store.source(provider, self.owner, self.shared)

    def has(self, provider: str) -> bool:
        return self.store.has(provider, self.owner, self.shared)

    def get(self, provider: str):
        return self.store.get(provider, self.owner, self.shared)

    def put(self, provider: str, key: str) -> None:
        self.store.put(provider, key, self.owner if self.own_writes else None)

    def delete(self, provider: str) -> bool:
        return self.store.delete(provider, self.owner if self.own_writes else None)


# ------------------------------------------------------------------------------------------------------------ wiring
def build_routed_pipeline(ctl, cfg: RoutingConfig, keys: SecretStore, env=os.environ, *, ollama=None, paid_transport: Callable | None = None,
                          http=None, source=None) -> Pipeline:
    """One provider per agent from an APPROVED config. Everything is injectable so tests use mocks. A missing key refuses the build;
    it never substitutes a local or another paid model."""
    from .adapters import CompositeSource
    from .adapters.arxiv import ArxivSource
    from .adapters.http import AllowlistedHttp
    from .adapters.ollama import OllamaTransport
    for prov in cfg.paid_providers:
        if not keys.has(prov):
            raise ProviderKeyMissing(f"no API key stored for {prov}")
    num_ctx = int(env.get("RM_LOCAL_NUM_CTX", "8192"))
    transports: dict[str, object] = {}
    models, est = {}, {"analysis": 0, "verification": 0, "synthesis": 0}
    for agent, a in cfg.assignments.items():
        if a.paid:
            if a.provider not in transports:
                key = keys.get(a.provider)
                if paid_transport is not None:
                    transports[a.provider] = paid_transport(a.provider, key)
                else:
                    from .adapters.anthropic_transport import AnthropicTransport
                    transports[a.provider] = AnthropicTransport(api_key=key)
            models[agent] = LLMProvider(transports[a.provider], a.model_id, a.prices(), max_tokens=a.max_output_tokens)
            est[agent] = a.per_call_microusd()
        else:
            if "ollama" not in transports:
                transports["ollama"] = ollama or OllamaTransport(env.get("RM_OLLAMA_URL", "http://127.0.0.1:11434"), num_ctx=num_ctx)
            transports["ollama"].ensure_installed(a.model_id)  # lists installed models; never downloads
            models[agent] = LLMProvider(transports["ollama"], a.model_id, FREE, max_tokens=a.max_output_tokens,
                                        max_input_tokens=num_ctx - a.max_output_tokens - 256)
    if source is None:
        from .adapters.openalex import OpenAlexSource
        http = http or AllowlistedHttp({"api.openalex.org", "export.arxiv.org"})
        source = CompositeSource([OpenAlexSource(http, mailto=env.get("RM_MAILTO")), ArxivSource(http)])
    return Pipeline(ctl, source, models["analysis"], models=models, estimates=est, plan_guard=lambda plan: assert_routed_plan(plan, cfg),
                    eval_mode="live")
