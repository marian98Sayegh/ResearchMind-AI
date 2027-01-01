"""Stage 9: local HTTP API over the controller. Thin by design: every rule (ownership, approval, idempotency, budget, leases) lives in the
Controller; this layer authenticates, validates, maps errors, and runs research cycles on a bounded worker pool.

Security posture (see docs/API.md): bearer tokens stored only as SHA-256 hashes; a project is visible only to its owner (everyone else gets the
same 404 as for a missing project); no request body, header or exception message is ever logged or returned; binds to loopback by default;
local-only plans (budget 0, free sources) are the only plans the API accepts, so no paid provider can be reached through it."""
from __future__ import annotations
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from typing import Callable
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, SecretStr
from . import api_models as M
from .contracts import Plan
from .controller import Controller, Principal
from .errors import (ProviderKeyMissing, RoutingNotApproved, RoutingRefused, BudgetExceeded, ControllerError, IdempotencyConflict, InvalidState, InvalidTask, ReportValidationError, ResearchDisabled, RunBlocked, StaleLease, StoppingCriteriaMet, Unauthorized)
from .local import FREE_SOURCES, LocalRefused, assert_local_plan
from .accounts import AccountError, Accounts, Session, normalize_email
from .routing import DISCLOSURES as ROUTING_DISCLOSURES, PROVIDERS, RoutingConfig, SecretStore, build_routed_pipeline, default_config
from .security import HSTS, LOOPBACK_HOSTS, SECURITY_HEADERS, ApiConfig, ConfigError, FailureThrottle, RateLimiter, _loopback_origin, client_address, host_allowed

log = logging.getLogger("researchmind.api")
IDEM_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
MAX_BODY = 64 * 1024
DISCLOSURES = (
    "Full-text analysis is deferred: findings come from titles and abstracts only.",
    "Relation thresholds (overlap bands, direction wording) are uncalibrated; no relation accuracy is claimed.",
    "Statistical acceptance of verification quality is pending: the labeled benchmark is far below the 30 items per metric needed for any reported rate.",
    "Similar wording is not independent replication. 'possible_independent_replication' means only a structural match (same reported quantity and "
    "context in different papers); it has not been independently confirmed.",
    "Candidate contradictions are flagged for review, not resolved; both findings are kept.",
)
RELATION_LABELS = {"INDEPENDENT_REPLICATION": "possible_independent_replication", "PARAPHRASE": "similar_wording", "DIRECT_CONTRADICTION": "candidate_contradiction"}


# ------------------------------------------------------------------ authentication
def parse_token_hashes(raw: str | None) -> dict[str, str | tuple[str, date]]:
    """RM_API_TOKEN_HASHES = 'user:sha256hex[:YYYY-MM-DD],...'. Only hashes are configured, never the tokens themselves. The optional last field is
    the day after which the token stops working (rotation: add the new hash, later drop the old one, or let it expire)."""
    out: dict[str, str | tuple[str, date]] = {}
    for item in filter(None, (x.strip() for x in (raw or "").split(","))):
        user, _, rest = item.partition(":")
        digest, _, expiry = rest.partition(":")
        if not user or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("RM_API_TOKEN_HASHES entries must look like user:<64 hex chars>[:YYYY-MM-DD]")
        try:
            out[digest] = (user, date.fromisoformat(expiry)) if expiry else user
        except ValueError:
            raise ValueError("RM_API_TOKEN_HASHES expiry must be YYYY-MM-DD") from None
    return out


def parse_scheduler_tokens(raw: str | None) -> dict[str, tuple[str, date | None, str]]:
    """RM_API_SCHEDULER_TOKENS = 'owner_user:sha256hex:project_uuid[:YYYY-MM-DD],...'. A scheduler token acts as that owner but ONLY for one project and only
    for the scheduling calls (eligibility, start a run, read that project's runs). Everything else answers 403, so a leaked n8n token cannot read
    reports, approve plans, change routing or touch any other project."""
    out: dict[str, tuple[str, date | None, str]] = {}
    for item in filter(None, (x.strip() for x in (raw or "").split(","))):
        parts = item.split(":")
        if len(parts) not in (3, 4) or not parts[0] or not re.fullmatch(r"[0-9a-f]{64}", parts[1]):
            raise ValueError("RM_API_SCHEDULER_TOKENS entries must look like owner:<64 hex>:<project uuid>[:YYYY-MM-DD]")
        try:
            pid = str(uuid.UUID(parts[2]))
            out[parts[1]] = (parts[0], date.fromisoformat(parts[3]) if len(parts) == 4 else None, pid)
        except ValueError:
            raise ValueError("RM_API_SCHEDULER_TOKENS needs a valid project uuid and YYYY-MM-DD expiry") from None
    return out


def scope_allows(scope: str, method: str, path: str) -> bool:
    s = re.escape(scope)
    return any(m == method and re.fullmatch(p, path) for m, p in (
        ("GET", rf"/v1/projects/{s}/eligibility"), ("POST", rf"/v1/projects/{s}/runs"), ("GET", rf"/v1/projects/{s}/runs"),
        ("GET", rf"/v1/projects/{s}/runs/[0-9a-fA-F-]{{36}}")))


_ID = r"[0-9a-fA-F-]{36}"
DEMO_READ = re.compile(rf"/v1/providers|/v1/projects(/{_ID}(/(plan-versions|eligibility|routing|runs|activity|contradictions|reports/latest|metrics|runs/{_ID}|claims/{_ID}))?)?")


def demo_readable(method: str, path: str) -> bool:
    """What an anonymous visitor may request on the public demo: read-only (GET) views of projects. The visitor is the demo owner, who owns only the
    synthetic demo project, so every other project answers 404 exactly as for any non-owner."""
    return method == "GET" and DEMO_READ.fullmatch(path) is not None


def is_loopback(host: str) -> bool:
    import ipaddress
    return host == "localhost" or ipaddress.ip_address(host).is_loopback


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _authenticate(hashes: dict, authorization: str | None) -> Principal | None:
    """The Principal for a valid, unexpired bearer token, else None."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and token:
        digest, entry = token_hash(token.strip()), None
        for known, value in hashes.items():  # compare every entry in constant time
            if hmac.compare_digest(known, digest):
                entry = value
        user, expiry, scope = (*entry, None)[:3] if isinstance(entry, tuple) else (entry, None, None)
        if user and (expiry is None or datetime.now(timezone.utc).date() <= expiry):
            return Principal(user, scope)
    return None


class BodyLimit:
    """Pure ASGI middleware: counts the bytes actually received, so a chunked body without a Content-Length cannot slip past the size limit."""

    def __init__(self, app, limit: int = MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen = 0

        async def counted():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    raise HTTPException(413, "request_too_large")
            return msg
        await self.app(scope, counted, send)


# ------------------------------------------------------------------ safe asynchronous execution
class Busy(Exception):
    pass


class RunExecutor:
    """Bounded worker pool for research cycles. A slot is reserved BEFORE a run is started, so a full pool never leaves a leased run with no worker.
    A heartbeat thread renews the run lease while a long local-model task runs; if the process dies, the lease expires and the next request resumes."""

    def __init__(self, ctl: Controller, *, max_workers: int = 1, max_waiting: int = 2):
        self.ctl, self._pool = ctl, ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="rm-run")
        self._slots = threading.BoundedSemaphore(max_workers + max_waiting)
        self._idle = threading.Condition()
        self._active = 0

    def reserve(self) -> None:
        if not self._slots.acquire(blocking=False):
            raise Busy()
        with self._idle:
            self._active += 1

    def release(self) -> None:
        self._slots.release()
        with self._idle:
            self._active -= 1
            self._idle.notify_all()

    def submit(self, pipeline, who: Principal, project_id, start) -> None:
        self._pool.submit(self._job, pipeline, who, project_id, start)

    def _job(self, pipeline, who, project_id, start) -> None:
        stop = threading.Event()

        def beat():
            while not stop.wait(self.ctl.lease_ttl.total_seconds() / 3):
                try:
                    self.ctl.heartbeat(start.handle)
                except ControllerError:
                    return
        threading.Thread(target=beat, daemon=True).start()
        try:
            pipeline.execute(who, project_id, start)
        except Exception as e:  # noqa: BLE001  never log the message: it may carry connection strings or provider text
            log.error("run %s failed: %s", start.run_id, type(e).__name__)
            try:
                self.ctl.commit_run(start.handle, "failed", {"error": type(e).__name__}, {"stage": "research"})
            except ControllerError:
                pass  # lease already lost or run already closed: the next run recovers from the last checkpoint
        finally:
            stop.set()
            self.release()

    def wait_idle(self, timeout: float = 60) -> bool:
        with self._idle:
            return self._idle.wait_for(lambda: self._active == 0, timeout)


# ------------------------------------------------------------------ request models
class CreateProject(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    plan: Plan


class Decision(BaseModel):
    approve: bool


class RoutingDecision(BaseModel):
    approve: bool
    confirm_paid: bool = False  # explicit: "I understand this agent set uses a paid provider"
    confirm_budget_microusd: int | None = None  # explicit: the exact plan budget the routing will run under


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)  # SecretStr: never printed in a repr, log line or validation error
    display_name: str = Field(default="", max_length=80)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)


class EmailIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class TokenIn(BaseModel):
    token: SecretStr = Field(min_length=20, max_length=200)


class ResetIn(TokenIn):
    new_password: SecretStr = Field(min_length=1, max_length=1024)


class ChangePasswordIn(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=1024)
    new_password: SecretStr = Field(min_length=1, max_length=1024)


class ProviderKey(BaseModel):
    key: SecretStr = Field(min_length=16, max_length=512)  # SecretStr: never printed in a repr, log line or validation error


def _need_local(plan: Plan) -> None:
    """Free literature sources only. A plan MAY carry a budget now (the owner approves it); whether anything paid can run is decided by the
    approved model routing and the run guard, not here."""
    if not set(plan.approved_sources) <= FREE_SOURCES:
        raise HTTPException(400, f"free sources only: {sorted(FREE_SOURCES)}")


def _idem(key: str | None) -> str:
    if not key or not IDEM_RE.fullmatch(key):
        raise HTTPException(400, "Idempotency-Key header required (8-128 chars: letters, digits . _ : -)")
    return key


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def create_app(ctl: Controller, *, token_hashes: dict, pipeline_factory: Callable[[], object] | None = None,
               executor: RunExecutor | None = None, config: ApiConfig | None = None, clock: Callable[[], float] | None = None,
               mode: str = "local", secrets: SecretStore | None = None, routed_builder: Callable | None = None,
               admin_users: set[str] | None = None, scheduler_tokens: dict | None = None,
               accounts: Accounts | None = None, demo_owner: str | None = None, static_dir: str | None = None) -> FastAPI:
    """mode: 'local' (real research), 'fixture_demo' (synthetic data on a loopback server; the dashboard shows a banner) or 'public_demo' (the hosted
    demo: accounts only, no tokens, research execution refused by the Controller AND here, anonymous visitors read the synthetic project owned by `demo_owner`).
    static_dir: optionally serve a built dashboard from the same origin (single-origin hosting)."""
    if mode not in ("local", "fixture_demo", "public_demo"):
        raise ValueError("mode must be 'local', 'fixture_demo' or 'public_demo'")
    public = mode == "public_demo"
    if demo_owner is not None and not public:
        raise ConfigError("demo_owner is only for mode='public_demo'")
    if public:
        if accounts is None:
            raise ConfigError("public_demo needs accounts enabled")
        if getattr(ctl, "research_enabled", True) is not False:
            raise ConfigError("public_demo needs a Controller built with research_enabled=False")
        if token_hashes or (scheduler_tokens if scheduler_tokens is not None else os.environ.get("RM_API_SCHEDULER_TOKENS")) or (admin_users if admin_users is not None else os.environ.get("RM_API_ADMIN_USERS")):
            raise ConfigError("public_demo accepts no bearer, scheduler or admin tokens")
        if pipeline_factory is not None or routed_builder is not None:
            raise ConfigError("public_demo builds no research pipeline")
    scheduler = parse_scheduler_tokens(os.environ.get("RM_API_SCHEDULER_TOKENS")) if scheduler_tokens is None else scheduler_tokens
    if set(scheduler) & set(token_hashes):
        raise RuntimeError("a scheduler token must not also be a general token")
    token_hashes = {**token_hashes, **scheduler}
    if not token_hashes and accounts is None:
        raise RuntimeError("no API tokens configured: set RM_API_TOKEN_HASHES (see scripts/make_api_token.py) or enable accounts")
    app = FastAPI(title="ResearchMind V2.1 local API", docs_url=None, redoc_url=None, openapi_url=None)  # no public schema/docs surface
    app.state.executor = executor or RunExecutor(ctl)
    app.state.dsn = ctl.dsn
    cfg = config or ApiConfig()
    tick = {"clock": clock} if clock else {}
    if accounts is not None and not cfg.secure_cookies and (any(h not in LOOPBACK_HOSTS for h in cfg.allowed_hosts) or any(not _loopback_origin(o) for o in cfg.cors_origins)):
        raise ConfigError("accounts on anything but loopback need HTTPS: set RM_COOKIE_SECURE=1 (Secure, __Host- session cookie) and serve over TLS")
    cookie_name = "__Host-rm_session" if cfg.secure_cookies else "rm_session"
    ip_limit, user_limit, run_limit, auth_limit = (RateLimiter(n, **tick) for n in (cfg.rate_ip_per_min, cfg.rate_user_per_min, cfg.rate_runs_per_min, cfg.rate_auth_per_min))
    acct_fail, mail_throttle = FailureThrottle(cfg.account_fail_max, 900, **tick), FailureThrottle(5, 900, **tick)  # per account / per address, 15 minutes
    auth_fail = FailureThrottle(cfg.auth_max_failures, cfg.auth_window_seconds, **tick)
    addr = lambda request: client_address(request.client.host if request.client else None, request.headers.get("x-forwarded-for"), cfg.trust_proxy_hops)
    signup_ip = FailureThrottle(cfg.signups_per_ip_per_hour or 1, 3600, **tick)
    limited = lambda wait: HTTPException(429, "rate_limited", headers={"Retry-After": str(wait)})
    keys = secrets or SecretStore()
    admins = admin_users if admin_users is not None else {u.strip() for u in os.environ.get("RM_API_ADMIN_USERS", "").split(",") if u.strip()}
    build_routed = (lambda cfg, scope: routed_builder(cfg)) if routed_builder else (lambda cfg, scope: build_routed_pipeline(ctl, cfg, scope))

    def key_scope(p: Principal):
        """Whose provider keys a caller may see and use. A signed-in account: its own keys only (plus the server's shared keys if it is a configured
        administrator). A bearer token (API client, n8n): the shared keys, as before accounts existed."""
        return keys.scope(p.user_id, shared=p.kind == "token" or p.user_id in admins, own_writes=p.kind == "session")

    def can_manage_keys(p: Principal) -> bool:
        return p.kind == "session" or p.user_id in admins
    def _research_off(*_a, **_k):
        raise ResearchDisabled("research is disabled on the public demo")
    factory = _research_off if public else (pipeline_factory or (lambda: __import__("backend.researchmind.local", fromlist=["x"]).build_local_pipeline(ctl)))
    if public:
        build_routed = _research_off
    cache: dict = {}
    build_lock = threading.Lock()

    def pipeline():
        with build_lock:
            if "p" not in cache:
                cache["p"] = factory()  # lazy: the API starts even while the local model server is down
            return cache["p"]

    SAFE = ("GET", "HEAD", "OPTIONS")

    def origin_refused(request: Request, *, required: bool) -> bool:
        """True when the Origin header names a site we do not serve. Browsers always send it on cross-site writes; non-browser clients may omit it,
        which is accepted only where `required` is false (sign-in and sign-up have no session to protect yet)."""
        origin = request.headers.get("origin")
        if origin is None:
            return required
        host = request.headers.get("host", "")
        own = (f"{request.url.scheme}://{host}", f"https://{host}") if cfg.secure_cookies else (f"{request.url.scheme}://{host}",)  # behind a TLS-terminating proxy the socket scheme is http
        return origin.rstrip("/") not in (*cfg.cors_origins, *own)

    def session_principal(request: Request) -> tuple[Principal, str] | None:
        """(Principal, session token) for a valid cookie session. A write needs the CSRF token AND an allowed Origin, else 403."""
        token = request.cookies.get(cookie_name)
        s = accounts.session(token) if accounts is not None and token else None
        if s is None:
            return None
        if request.method not in SAFE and (origin_refused(request, required=True) or not accounts.csrf_ok(token, request.headers.get("x-csrf-token"))):
            raise HTTPException(403, "csrf_failed")
        return Principal(s.user.user_id, None, "session"), token

    def who(request: Request, authorization: str | None = Header(default=None)) -> Principal:
        ip = addr(request)
        if (wait := auth_fail.blocked(ip)):  # locked out: the token is not even checked, so guessing gains nothing during the lockout
            raise limited(wait)
        sp = None if authorization else session_principal(request)
        if sp is not None:
            p = sp[0]
        elif public and demo_owner and not authorization and not request.cookies.get(cookie_name) and demo_readable(request.method, request.url.path):
            ok, wait = user_limit.allow(f"demo:{ip}")  # anonymous visitors are limited per address, never through a shared bucket
            if not ok:
                raise limited(wait)
            return Principal(demo_owner, None, "demo")
        else:
            if not authorization and request.cookies.get(cookie_name):
                raise HTTPException(401, "authentication required")  # a stale cookie is not a guessing attempt: it is not counted against the address
            p = _authenticate(token_hashes, authorization)
            if p is None:
                auth_fail.failure(ip)
                raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
            auth_fail.success(ip)
        if p.scope is not None and not scope_allows(p.scope, request.method, request.url.path):
            raise HTTPException(403, "forbidden_scope")  # a project-scoped scheduler token does scheduling calls for its own project only
        ok, wait = user_limit.allow(p.user_id)
        if not ok:
            raise limited(wait)
        return p

    # ---- errors: fixed, generic bodies. Never an exception message, a DSN, a header or an input value.
    def err(status: int, code: str) -> JSONResponse:
        return JSONResponse({"error": code}, status_code=status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(Unauthorized)
    async def _unauth(_, __):
        return err(404, "not_found")  # unknown project and someone else's project look identical

    @app.exception_handler(AccountError)
    async def _account(_, e: AccountError):
        return JSONResponse({"error": e.code, **({"reason": e.detail} if e.detail else {})}, status_code=e.status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(ResearchDisabled)
    async def _research_disabled(_, __):
        return err(403, "disabled_in_public_demo")

    @app.exception_handler(IdempotencyConflict)
    async def _idem_conflict(_, __):
        return err(409, "idempotency_key_reused_with_different_request")

    for exc, status, code in ((InvalidState, 409, "invalid_state"), (StoppingCriteriaMet, 409, "stopping_criteria_met"), (RunBlocked, 409, "run_blocked"), (RoutingNotApproved, 409, "routing_not_approved"), (ProviderKeyMissing, 409, "provider_key_missing"), (RoutingRefused, 409, "routing_refused"), (StaleLease, 409, "stale_lease"), (BudgetExceeded, 409, "budget_exceeded"),
                              (ReportValidationError, 409, "report_invalid"), (InvalidTask, 400, "invalid_request")):
        app.add_exception_handler(exc, lambda _, __, s=status, c=code: err(s, c))

    @app.exception_handler(RequestValidationError)
    async def _validation(_, e: RequestValidationError):
        return JSONResponse({"error": "invalid_request", "fields": [{"loc": list(x["loc"]), "type": x["type"]} for x in e.errors()]}, status_code=422)

    @app.exception_handler(HTTPException)
    async def _http(_, e: HTTPException):
        return JSONResponse({"error": str(e.detail)}, status_code=e.status_code, headers=e.headers)

    @app.exception_handler(Exception)
    async def _any(_, e: Exception):
        log.error("unhandled %s", type(e).__name__)
        return err(500, "internal_error")

    app.add_middleware(BodyLimit)  # registered before `guard`, so it sits INSIDE it: its error then reaches the normal exception handlers

    @app.middleware("http")
    async def guard(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        probe = request.method in ("GET", "HEAD") and request.url.path == "/healthz"  # the one static liveness answer: platform probes and the container's own check do not send our Host name
        if not probe and not host_allowed(request.headers.get("host"), cfg.allowed_hosts):  # DNS-rebinding defence for everything else, /readyz included
            resp = err(400, "invalid_host")
        elif not (rate := ip_limit.allow(addr(request)))[0]:
            resp = err(429, "rate_limited")
            resp.headers["Retry-After"] = str(rate[1])
        elif int(request.headers.get("content-length") or 0) > MAX_BODY:
            resp = err(413, "request_too_large")
        else:
            resp = await call_next(request)
        resp.headers.update(SECURITY_HEADERS)
        if static_dir is not None and not request.url.path.startswith(("/v1/", "/healthz", "/readyz")):
            resp.headers["Content-Security-Policy"] = "frame-ancestors 'none'"  # the dashboard's own policy is the <meta> tag in index.html
            resp.headers["Cache-Control"] = "no-cache"
            resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if cfg.hsts:
            resp.headers["Strict-Transport-Security"] = HSTS
        resp.headers["X-Request-Id"] = rid
        log.info("%s %s %s %s", rid, request.method, request.url.path, resp.status_code)  # method and path only: no headers, no query, no body
        return resp

    if cfg.cors_origins:  # outermost, so even errors (401, 429, 413) are readable by an allowed dashboard; default: no CORS headers at all
        app.add_middleware(CORSMiddleware, allow_origins=list(cfg.cors_origins), allow_credentials=accounts is not None, allow_methods=["GET", "POST", "PUT", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-CSRF-Token"], expose_headers=["X-Request-Id", "Retry-After"], max_age=600)

    # ---- routes
    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/v1/meta", response_model=M.Meta)
    def meta():
        """Unauthenticated and harmless: which kind of data this server holds, so a client can label it before anyone signs in."""
        label = ("PUBLIC DEMO: synthetic data; live research is switched off on this server" if public else
                 "FIXTURE DEMO: synthetic data, not real research" if mode == "fixture_demo" else "Local research (free sources, local model)")
        return {"mode": mode, "label": label, "local_only": not public, "api_version": "v1", "demo_available": bool(public and demo_owner), "research_enabled": not public}

    @app.get("/readyz")
    def readyz():
        """Readiness (database reachable). /healthz stays a pure liveness probe, so a sleeping free-tier database never makes the host restart the service."""
        try:
            ctl.ping()
        except Exception as e:  # noqa: BLE001
            log.error("not ready: %s", type(e).__name__)
            return err(503, "not_ready")
        return {"ok": True}

    def no_research() -> None:
        if public:
            raise HTTPException(403, "disabled_in_public_demo")

    if public:
        @app.get("/v1/client-address", include_in_schema=False)
        def client_addr(request: Request):
            """Shows a caller only what this server sees of THEM, so RM_TRUST_PROXY_HOPS can be checked after a deploy: `address` must be your own public
            address, and `forwarded_entries` is how many proxies appended to X-Forwarded-For (it should equal the configured hops)."""
            fwd = request.headers.get("x-forwarded-for") or ""
            return {"address": addr(request), "forwarded_entries": len([x for x in fwd.split(",") if x.strip()]), "trusted_hops": cfg.trust_proxy_hops}

    # ---- accounts (Stage 18). Every answer about an address is the same whether or not the address is known; the owner learns the truth by e-mail.
    def accts() -> Accounts:
        if accounts is None:
            raise HTTPException(503, "accounts_disabled")
        return accounts

    def gate(request: Request) -> str:
        ip = addr(request)
        if (wait := auth_fail.blocked(ip)):
            raise limited(wait)
        ok, wait = auth_limit.allow(ip)
        if not ok:
            raise limited(wait)
        if origin_refused(request, required=False):
            raise HTTPException(403, "origin_not_allowed")
        return ip

    ekey = lambda email: hashlib.sha256(normalize_email(email).lower().encode()).hexdigest()

    def mail_note(what: str) -> dict:
        mode = accts().mailer.mode
        if mode == "local_test":
            return {"mail_mode": mode, "simulated": True, "note": "Local test mode: no email was sent. The message was written to the local test mailbox on the server (see docs/ACCOUNTS.md)."}
        return {"mail_mode": mode, "simulated": False, "note": f"If this address can be used, an email about {what} has been handed to the mail server. Check your inbox and your spam folder."}

    def delivered_or_503(d) -> None:
        if d is not None and d.outcome == "failed":
            raise HTTPException(503, "email_delivery_failed")  # never claim a message went out when the mailer said it did not

    def set_session_cookie(resp: Response, token: str, expires: datetime) -> None:
        age = max(1, int((expires - datetime.now(timezone.utc)).total_seconds()))
        resp.set_cookie(cookie_name, token, max_age=age, httponly=True, secure=cfg.secure_cookies, samesite="strict", path="/")

    def clear_session_cookie(resp: Response) -> None:
        resp.delete_cookie(cookie_name, path="/", secure=cfg.secure_cookies, httponly=True, samesite="strict")

    def user_out(u) -> dict:
        return {"user_id": u.user_id, "email": u.email, "display_name": u.display_name}

    @app.post("/v1/auth/register", status_code=202, response_model=M.AccountNotice)
    def register(body: RegisterIn, request: Request):
        a = accts()
        ip = gate(request)
        if cfg.signups_per_ip_per_hour:
            if (wait := signup_ip.blocked(ip)):
                raise limited(wait)
            signup_ip.failure(ip)  # counts every attempt from this address, successful or not
        if cfg.max_signups_per_day or cfg.max_users:
            day, total = a.signup_counts()
            if (cfg.max_signups_per_day and day >= cfg.max_signups_per_day) or (cfg.max_users and total >= cfg.max_users):
                raise HTTPException(503, "signups_paused")  # the same answer for every address: it reveals nothing about any account
        delivered_or_503(a.register(body.email, body.password.get_secret_value(), body.display_name))
        return {"status": "verification_required", **mail_note("verifying your account")}

    @app.post("/v1/auth/verify-email", response_model=M.AccountNotice)
    def verify_email(body: TokenIn, request: Request):
        a = accts()
        gate(request)
        a.verify_email(body.token.get_secret_value())
        return {"status": "verified", "note": "Your email address is verified and the account is active. You can sign in."}

    @app.post("/v1/auth/resend-verification", status_code=202, response_model=M.AccountNotice)
    def resend_verification(body: EmailIn, request: Request):
        a = accts()
        gate(request)
        k = ekey(body.email)
        if not mail_throttle.blocked(k):
            mail_throttle.failure(k)
            delivered_or_503(a.resend_verification(body.email))
        return {"status": "verification_required", **mail_note("verifying your account")}

    @app.post("/v1/auth/login", response_model=M.LoginOut)
    def login(body: LoginIn, request: Request):
        a = accts()
        ip = gate(request)
        k = ekey(body.email)
        if (wait := acct_fail.blocked(k)):
            raise limited(wait)
        try:
            res = a.login(body.email, body.password.get_secret_value())
        except AccountError as e:
            if e.code == "invalid_credentials":
                auth_fail.failure(ip)
                acct_fail.failure(k)
            raise
        auth_fail.success(ip)
        acct_fail.success(k)
        resp = JSONResponse({"user": user_out(res.user), "csrf_token": res.csrf_token, "expires_at": res.expires_at.isoformat()})
        set_session_cookie(resp, res.session_token, res.expires_at)
        return resp

    @app.get("/v1/auth/session", response_model=M.SessionOut)
    def current_session(request: Request):
        """Who is signed in, and the CSRF token to send on writes. Anyone may ask; a stranger just learns 'not authenticated'."""
        if accounts is None:
            return {"authenticated": False}
        token = request.cookies.get(cookie_name)
        s = accounts.session(token) if token and not origin_refused(request, required=False) else None
        if s is None:
            return {"authenticated": False, "mail_mode": accounts.mailer.mode}
        return {"authenticated": True, "user": user_out(s.user), "csrf_token": accounts.csrf_for(token), "expires_at": s.expires_at.isoformat(), "mail_mode": accounts.mailer.mode}

    @app.post("/v1/auth/logout", status_code=204)
    def logout(request: Request):
        a = accts()
        gate(request)
        sp = session_principal(request)
        if sp is not None:
            a.logout(a.session(sp[1]))
        resp = Response(status_code=204)
        clear_session_cookie(resp)
        return resp

    @app.post("/v1/auth/logout-everywhere", status_code=204)
    def logout_everywhere(request: Request):
        a = accts()
        gate(request)
        sp = session_principal(request)
        if sp is None:
            raise HTTPException(401, "authentication required")
        a.logout_everywhere(sp[0].user_id)
        resp = Response(status_code=204)
        clear_session_cookie(resp)
        return resp

    @app.post("/v1/auth/password-reset/request", status_code=202, response_model=M.AccountNotice)
    def reset_request(body: EmailIn, request: Request):
        a = accts()
        gate(request)
        k = ekey(body.email)
        if not mail_throttle.blocked(k):
            mail_throttle.failure(k)
            delivered_or_503(a.request_reset(body.email))
        return {"status": "reset_requested", **mail_note("resetting your password")}

    @app.post("/v1/auth/password-reset/confirm", response_model=M.AccountNotice)
    def reset_confirm(body: ResetIn, request: Request):
        a = accts()
        gate(request)
        a.reset_password(body.token.get_secret_value(), body.new_password.get_secret_value())
        return {"status": "password_changed", "note": "Your password was changed and every session was signed out. Sign in with the new password."}

    @app.post("/v1/auth/change-password", response_model=M.AccountNotice)
    def change_password(body: ChangePasswordIn, request: Request):
        a = accts()
        gate(request)
        sp = session_principal(request)
        if sp is None:
            raise HTTPException(401, "authentication required")
        a.change_password(a.session(sp[1]), body.current_password.get_secret_value(), body.new_password.get_secret_value())
        return {"status": "password_changed", "note": "Your password was changed. Your other sessions were signed out."}

    @app.post("/v1/projects", status_code=201, response_model=M.ProjectCreated)
    def create_project(body: CreateProject, p: Principal = Depends(who), idem: str | None = Header(default=None, alias="Idempotency-Key")):
        _need_local(body.plan)
        key = _idem(idem)
        if cfg.max_projects_per_user and len(ctl.list_projects(p)) >= cfg.max_projects_per_user:
            raise HTTPException(409, "project_limit_reached")
        pid = ctl.create_project(p, body.title, body.plan, idem=(key, _digest("create", body.model_dump(mode="json"))))
        return {"project_id": str(pid), "status": "AWAITING_APPROVAL"}

    @app.get("/v1/projects", response_model=M.ProjectList)
    def projects(p: Principal = Depends(who)):
        return {"projects": ctl.list_projects(p)}

    @app.get("/v1/projects/{project_id}", response_model=M.ProjectStatus)
    def project(project_id: uuid.UUID, p: Principal = Depends(who)):
        return ctl.project_status(p, project_id)

    @app.get("/v1/projects/{project_id}/plan-versions", response_model=M.PlanVersionList)
    def plan_versions(project_id: uuid.UUID, p: Principal = Depends(who)):
        return {"versions": ctl.plan_versions(p, project_id)}

    @app.post("/v1/projects/{project_id}/plan-versions", status_code=201, response_model=M.VersionOut)
    def propose(project_id: uuid.UUID, body: Plan, p: Principal = Depends(who), idem: str | None = Header(default=None, alias="Idempotency-Key")):
        _need_local(body)
        key = _idem(idem)
        return {"version": ctl.propose_plan_version(p, project_id, body, idem=(key, _digest("propose", str(project_id), body.model_dump(mode="json"))))}

    @app.post("/v1/projects/{project_id}/plan-versions/{version}/decision", response_model=M.DecisionOut)
    def decide(project_id: uuid.UUID, version: int, body: Decision, p: Principal = Depends(who),
               idem: str | None = Header(default=None, alias="Idempotency-Key")):
        key = _idem(idem)
        ctl.approve_plan(p, project_id, version, approve=body.approve, idem=(key, _digest("decide", str(project_id), version, body.approve)))
        return {"decision": "approved" if body.approve else "rejected"}

    # ---- model routing and providers -----------------------------------------------------------------------------------------
    def providers_out(p: Principal) -> list[dict]:
        sc = key_scope(p)
        return [{"name": n, "kind": k, "configured": True if k == "local" else sc.has(n), "key_source": None if k == "local" else sc.source(n)}
                for n, k in PROVIDERS.items()]

    @app.get("/v1/providers", response_model=M.ProviderList)
    def providers(p: Principal = Depends(who)):
        return {"providers": providers_out(p), "can_manage_keys": can_manage_keys(p), "disclosures": ROUTING_DISCLOSURES}

    def _admin(p: Principal) -> None:
        if not can_manage_keys(p):  # a token needs RM_API_ADMIN_USERS (unset: nobody); a signed-in account always manages its own keys
            raise HTTPException(403, "forbidden")

    @app.put("/v1/providers/{name}/key", status_code=204)
    def set_key(name: str, body: ProviderKey, p: Principal = Depends(who)):
        no_research()
        _admin(p)
        try:
            key_scope(p).put(name, body.key.get_secret_value())
        except ValueError:
            raise HTTPException(400, "invalid_provider_or_key") from None
        log.info("provider key stored for %s", name if name in PROVIDERS else "?")  # the key is never logged
        return Response(status_code=204)

    @app.delete("/v1/providers/{name}/key", status_code=204)
    def delete_key(name: str, p: Principal = Depends(who)):
        no_research()
        _admin(p)
        if name not in PROVIDERS or not key_scope(p).delete(name):
            raise HTTPException(404, "not_found")
        return Response(status_code=204)

    @app.get("/v1/projects/{project_id}/routing", response_model=M.RoutingState)
    def routing_state(project_id: uuid.UUID, p: Principal = Depends(who)):
        st = ctl.routing_state(p, project_id)
        act, dflt = st["active"], default_config()
        current = None
        if act is not None and act["paid"]:
            current = act["approved_plan_version"] == st["plan_version"] and act["approved_budget_microusd"] == st["plan_budget_microusd"]
        return {"effective": act["mode"] if act else "local", "is_default": act is None, "active": act, "versions": st["versions"],
                "default_assignments": {k: v.model_dump() for k, v in dflt.assignments.items()}, "agents": list(dflt.assignments),
                "plan_version": st["plan_version"], "plan_budget_microusd": st["plan_budget_microusd"], "approval_current": current,
                "providers": providers_out(p), "can_manage_keys": can_manage_keys(p), "disclosures": ROUTING_DISCLOSURES}

    @app.post("/v1/projects/{project_id}/routing", status_code=201, response_model=M.VersionOut)
    def propose_routing(project_id: uuid.UUID, body: RoutingConfig, p: Principal = Depends(who), idem: str | None = Header(default=None, alias="Idempotency-Key")):
        no_research()
        key = _idem(idem)
        return {"version": ctl.propose_routing(p, project_id, body, idem=(key, _digest("routing", str(project_id), body.model_dump(mode="json"))))}

    @app.post("/v1/projects/{project_id}/routing/{version}/decision", response_model=M.DecisionOut)
    def decide_routing(project_id: uuid.UUID, version: int, body: RoutingDecision, p: Principal = Depends(who),
                       idem: str | None = Header(default=None, alias="Idempotency-Key")):
        no_research()
        key = _idem(idem)
        d = ctl.decide_routing(p, project_id, version, approve=body.approve, confirm_paid=body.confirm_paid, confirm_budget_microusd=body.confirm_budget_microusd,
                               idem=(key, _digest("routing-decide", str(project_id), version, body.model_dump(mode="json"))))
        return {"decision": d}

    def eligibility(p: Principal, project_id) -> dict:
        e = ctl.schedule_eligibility(p, project_id)
        if e["eligible"] and not e["local_default"]:  # paid routing also needs its stored key: the server never starts what it could not finish
            cfg = ctl.routing_for_run(p, project_id)
            missing = [x for x in (cfg.paid_providers if cfg else []) if not key_scope(p).has(x)]
            e["checks"].append({"name": "provider_key", "ok": not missing, "detail": "provider key stored" if not missing else "no API key stored for " + ", ".join(missing),
                                "code": None if not missing else "provider_key_missing"})
            if missing:
                e.update(eligible=False, reason_code="provider_key_missing", reason=e["checks"][-1]["detail"])
        return e

    @app.get("/v1/projects/{project_id}/eligibility", response_model=M.EligibilityOut)
    def project_eligibility(project_id: uuid.UUID, p: Principal = Depends(who)):
        return eligibility(p, project_id)

    @app.get("/v1/projects/{project_id}/runs", response_model=M.RunList)
    def runs(project_id: uuid.UUID, p: Principal = Depends(who)):
        return {"runs": ctl.list_runs(p, project_id)}

    @app.post("/v1/projects/{project_id}/runs", status_code=202, response_model=M.RunStarted)
    def start_run(project_id: uuid.UUID, p: Principal = Depends(who), idem: str | None = Header(default=None, alias="Idempotency-Key")):
        no_research()
        ctl.project_status(p, project_id)  # authorization first: a stranger learns nothing, not even whether the pool is busy
        if p.scope is not None:  # scheduled start: re-check eligibility here (the workflow's own check is only a courtesy) and use the server's daily key
            e = eligibility(p, project_id)
            if not e["eligible"]:
                return JSONResponse({"error": "not_eligible", "reason_code": e["reason_code"]}, status_code=409, headers={"Cache-Control": "no-store"})
            key = e["schedule_key"]
        else:
            key = _idem(idem)
        ok, wait = run_limit.allow(p.user_id)
        if not ok:
            raise limited(wait)
        routing = ctl.routing_for_run(p, project_id)  # None = the default local pipeline; paid routing must match the approved plan and budget
        try:
            if routing is None:
                pipe = pipeline()
            else:
                for prov in routing.paid_providers:
                    if not key_scope(p).has(prov):
                        raise ProviderKeyMissing(f"no API key stored for {prov}")
                pipe = build_routed(routing, key_scope(p))  # a missing key refuses here; it never swaps in another provider
        except RoutingRefused:
            raise
        except Exception as e:  # noqa: BLE001
            log.error("model pipeline unavailable: %s", type(e).__name__)
            if routing is None:
                cache.pop("p", None)
            raise HTTPException(503, "local_model_unavailable" if routing is None or not routing.paid else "model_provider_unavailable") from e
        ex: RunExecutor = app.state.executor
        try:
            ex.reserve()
        except Busy:
            raise HTTPException(429, "worker_pool_busy") from None
        try:
            s = ctl.start_run(p, project_id, key, worker_id=f"api-{uuid.uuid4().hex[:8]}", trigger_kind="schedule" if p.scope is not None else "manual")
        except BaseException:
            ex.release()
            raise
        if s.handle is None:  # duplicate key, or another run already live: nothing to execute
            ex.release()
            return JSONResponse({"run_id": str(s.run_id), "status": s.status}, status_code=409 if s.status == "busy" else 200)
        try:
            ex.submit(pipe, p, project_id, s)
        except BaseException:
            ex.release()  # the lease then simply expires and a later request resumes the run
            raise
        return {"run_id": str(s.run_id), "status": s.status}

    @app.get("/v1/projects/{project_id}/runs/{run_id}", response_model=M.RunStatus)
    def run_status(project_id: uuid.UUID, run_id: uuid.UUID, p: Principal = Depends(who)):
        row = ctl.run_status(p, project_id, run_id)
        if row is None:
            raise HTTPException(404, "not_found")
        return row

    @app.get("/v1/projects/{project_id}/activity", response_model=M.Activity)
    def activity(project_id: uuid.UUID, p: Principal = Depends(who)):
        return ctl.activity(p, project_id)

    @app.get("/v1/projects/{project_id}/claims/{claim_id}", response_model=M.ClaimDetail)
    def claim(project_id: uuid.UUID, claim_id: uuid.UUID, p: Principal = Depends(who)):
        row = ctl.claim_detail(p, project_id, claim_id)
        if row is None:
            raise HTTPException(404, "not_found")
        return row

    @app.get("/v1/projects/{project_id}/contradictions", response_model=M.ContradictionList)
    def contradictions(project_id: uuid.UUID, p: Principal = Depends(who)):
        return {"items": ctl.contradictions(p, project_id), "disclosures": list(DISCLOSURES)}

    @app.get("/v1/projects/{project_id}/reports/latest", response_model=M.ReportOut)
    def latest_report(project_id: uuid.UUID, p: Principal = Depends(who)):
        rep = ctl.latest_report(p, project_id)
        if rep is None:
            raise HTTPException(404, "not_found")
        stale = ctl.report_staleness(p, project_id, rep["report_id"])
        content = rep["content"] or {}
        return {"report_id": str(rep["report_id"]), "run_id": str(rep["run_id"]), "status": rep["status"], "stale": bool(stale),
                "markdown": content.get("markdown"), "statements": (content.get("synthesis") or {}).get("statements", []), "disclosures": list(DISCLOSURES)}

    @app.get("/v1/projects/{project_id}/metrics", response_model=M.MetricsOut)
    def metrics(project_id: uuid.UUID, p: Principal = Depends(who)):
        m = ctl.operational_metrics(p, project_id)
        m["relations"]["current_by_type"] = {RELATION_LABELS.get(k, k.lower()): v for k, v in m["relations"]["current_by_type"].items()}
        m["coverage"] = ctl.coverage(p, project_id)
        m["disclosures"] = list(DISCLOSURES)
        return m

    if static_dir is not None:  # single-origin hosting: the built dashboard is served last, so every API route above keeps precedence
        from pathlib import Path
        from starlette.staticfiles import StaticFiles
        if not (Path(static_dir) / "index.html").is_file():
            raise ConfigError("static_dir has no index.html: build the dashboard first (npm run build in frontend/)")
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    return app


def openapi_schema() -> dict:
    """The contract for the React dashboard and n8n. The running API serves no schema or docs; this is built offline (no database) and committed
    as docs/openapi.json (scripts/export_openapi.py), and a test keeps it in step with the code."""
    from datetime import timedelta
    from types import SimpleNamespace
    app = create_app(SimpleNamespace(dsn="", lease_ttl=timedelta(minutes=5)), token_hashes={"0" * 64: "x"})  # type: ignore[arg-type]
    schema = app.openapi()
    schema["components"].setdefault("securitySchemes", {})["bearerAuth"] = {"type": "http", "scheme": "bearer", "description": "Token from scripts/make_api_token.py"}
    schema["components"]["securitySchemes"]["cookieAuth"] = {"type": "apiKey", "in": "cookie", "name": "rm_session",
                                                              "description": "HttpOnly session cookie from POST /v1/auth/login; writes also need the X-CSRF-Token header from GET /v1/auth/session"}
    schema["security"] = [{"bearerAuth": []}, {"cookieAuth": []}]
    schema["paths"]["/healthz"]["get"]["security"] = []
    schema["paths"]["/readyz"]["get"]["security"] = []
    schema["paths"]["/v1/meta"]["get"]["security"] = []
    for path, item in schema["paths"].items():
        for method, op in item.items():
            if path.startswith("/v1/auth/"):  # accounts: public, or cookie + CSRF; no Idempotency-Key (a retry of a login or a reset is harmless)
                op["security"] = [{"cookieAuth": []}] if path in ("/v1/auth/logout", "/v1/auth/logout-everywhere", "/v1/auth/change-password") else []
                op.setdefault("responses", {}).update({"429": {"description": "rate limited; see Retry-After"}})
                continue
            if method == "post":
                op.setdefault("parameters", []).append({"name": "Idempotency-Key", "in": "header", "required": True, "schema": {"type": "string", "pattern": IDEM_RE.pattern}})
            if path not in ("/healthz", "/readyz", "/v1/meta"):
                op.setdefault("responses", {}).update({"401": {"description": "missing, wrong or expired token"}, "429": {"description": "rate limited; see Retry-After"}})
    schema["info"]["description"] = "Local-only API. Every response carries the limitations in `disclosures` where results are returned."
    return schema
