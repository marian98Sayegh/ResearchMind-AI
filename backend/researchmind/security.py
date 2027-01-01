"""Stage 10 API hardening building blocks. Pure and dependency-free (stdlib only): configuration with strict validation, a token-bucket rate limiter,
a failed-authentication throttle, Host-header checking (DNS-rebinding defence) and a streaming request-size limit. Nothing here touches the network."""
from __future__ import annotations
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Mapping

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_ORIGIN = re.compile(r"^(https?)://([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(:\d{1,5})?$")
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",  # this API serves data only, never pages
    "Cross-Origin-Resource-Policy": "same-origin",
}
HSTS = "max-age=31536000; includeSubDomains"


class ConfigError(ValueError):
    pass


def _loopback_origin(origin: str) -> bool:
    host = _ORIGIN.fullmatch(origin).group(2)
    return host in LOOPBACK_HOSTS


def parse_origins(raw: str | None) -> tuple[str, ...]:
    """Exact origins only. No '*', no 'null', no paths; plain http only for loopback (a local dev dashboard), everything else must be https."""
    out = []
    for item in filter(None, (x.strip() for x in (raw or "").split(","))):
        if item in ("*", "null") or not _ORIGIN.fullmatch(item):
            raise ConfigError(f"CORS origin not allowed: {item!r} (use exact origins like https://dashboard.example)")
        if item.startswith("http://") and not _loopback_origin(item):
            raise ConfigError(f"CORS origin must be https unless it is loopback: {item!r}")
        out.append(item.rstrip("/"))
    return tuple(dict.fromkeys(out))


def parse_hosts(raw: str | None) -> tuple[str, ...]:
    hosts = tuple(dict.fromkeys(x.strip().lower() for x in (raw or "").split(",") if x.strip())) or LOOPBACK_HOSTS
    if any("*" in h or "/" in h or " " in h for h in hosts):
        raise ConfigError("allowed hosts must be exact host names (no wildcards)")
    return hosts


@dataclass(frozen=True)
class ApiConfig:
    allowed_hosts: tuple[str, ...] = LOOPBACK_HOSTS
    cors_origins: tuple[str, ...] = ()  # default: none, i.e. same-origin only
    rate_ip_per_min: int = 300         # every request, by client address
    rate_user_per_min: int = 120       # authenticated requests, by user
    rate_runs_per_min: int = 6         # starting research cycles, by user
    auth_max_failures: int = 10        # failed logins per address inside the window before it is locked out
    auth_window_seconds: int = 300
    hsts: bool = False                 # set when TLS terminates at this server
    rate_auth_per_min: int = 20        # sign-up, sign-in, verification and reset requests, by client address
    account_fail_max: int = 8          # failed sign-ins per account inside 15 minutes before that account answers 429 for a while
    secure_cookies: bool = False       # Secure + __Host- session cookie. Required for anything that is not loopback (checked when accounts are enabled)
    trust_proxy_hops: int = 0          # reverse proxies in front of this server that append to X-Forwarded-For (0: use the socket address). Read from the RIGHT, never the left
    max_signups_per_day: int = 0       # 0 = no limit. New accounts created in any rolling 24 h; the daily cap is a cost and abuse ceiling for the hosted demo
    max_users: int = 0                 # 0 = no limit. Total accounts ever created
    signups_per_ip_per_hour: int = 0   # 0 = no limit. Sign-up attempts per client address per hour
    max_projects_per_user: int = 0     # 0 = no limit. Projects one account may own (public demo: a small number)

    def __post_init__(self):
        for name in ("rate_ip_per_min", "rate_user_per_min", "rate_runs_per_min", "auth_max_failures", "auth_window_seconds", "rate_auth_per_min", "account_fail_max"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} must be at least 1")
        for name in ("trust_proxy_hops", "max_signups_per_day", "max_users", "signups_per_ip_per_hour", "max_projects_per_user"):
            if getattr(self, name) < 0:
                raise ConfigError(f"{name} must not be negative")
        if self.trust_proxy_hops > 5:
            raise ConfigError("trust_proxy_hops above 5 is almost certainly a mistake")
        parse_origins(",".join(self.cors_origins))
        parse_hosts(",".join(self.allowed_hosts))

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, hsts: bool = False) -> "ApiConfig":
        num = lambda k, d: int(env.get(k, d))
        return cls(allowed_hosts=parse_hosts(env.get("RM_API_ALLOWED_HOSTS")), cors_origins=parse_origins(env.get("RM_API_CORS_ORIGINS")),
                   rate_ip_per_min=num("RM_API_RATE_IP_PER_MIN", cls.rate_ip_per_min), rate_user_per_min=num("RM_API_RATE_USER_PER_MIN", cls.rate_user_per_min),
                   rate_runs_per_min=num("RM_API_RATE_RUNS_PER_MIN", cls.rate_runs_per_min), auth_max_failures=num("RM_API_AUTH_MAX_FAILURES", cls.auth_max_failures),
                   auth_window_seconds=num("RM_API_AUTH_WINDOW_SECONDS", cls.auth_window_seconds), hsts=hsts,
                   rate_auth_per_min=num("RM_API_RATE_AUTH_PER_MIN", cls.rate_auth_per_min), account_fail_max=num("RM_API_ACCOUNT_FAIL_MAX", cls.account_fail_max),
                   secure_cookies=env.get("RM_COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes") or hsts,
                   trust_proxy_hops=num("RM_TRUST_PROXY_HOPS", 0), max_signups_per_day=num("RM_MAX_SIGNUPS_PER_DAY", 0), max_users=num("RM_MAX_USERS", 0),
                   signups_per_ip_per_hour=num("RM_SIGNUPS_PER_IP_PER_HOUR", 0), max_projects_per_user=num("RM_MAX_PROJECTS_PER_USER", 0))


def client_address(peer: str | None, forwarded: str | None, hops: int) -> str:
    """The caller's address. With `hops` trusted proxies in front, each appends the address it saw to X-Forwarded-For, so the true client is `hops` entries
    from the RIGHT; anything to its left was supplied by the client and is ignored. Malformed or missing data falls back to the socket peer."""
    import ipaddress
    if hops > 0 and forwarded:
        parts = [x.strip() for x in forwarded.split(",")]
        if len(parts) >= hops:
            try:
                return str(ipaddress.ip_address(parts[-hops]))
            except ValueError:
                pass
    return peer or "unknown"


def host_allowed(header: str | None, allowed: tuple[str, ...]) -> bool:
    """Host header without its port (IPv6 literals keep their brackets). Refusing unknown hosts defeats DNS-rebinding against a local server."""
    if not header:
        return False
    h = header.strip().lower()
    h = h[: h.index("]") + 1] if h.startswith("[") and "]" in h else h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    return h in allowed


class RateLimiter:
    """Token bucket per key: `per_minute` sustained, a burst of the same size. Thread-safe; memory is bounded by evicting idle keys."""

    def __init__(self, per_minute: int, *, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000):
        self.rate, self.cap, self.clock, self.max_keys = per_minute / 60.0, float(per_minute), clock, max_keys
        self._b: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        """-> (allowed, retry_after_seconds)."""
        with self._lock:
            now = self.clock()
            tokens, last = self._b.get(key, (self.cap, now))
            tokens = min(self.cap, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self._b[key] = (tokens - 1, now)
                self._evict(now)
                return True, 0
            self._b[key] = (tokens, now)
            return False, max(1, int((1 - tokens) / self.rate) + 1)

    def _evict(self, now: float) -> None:
        if len(self._b) > self.max_keys:  # drop the keys that have been idle longest
            for k, _ in sorted(self._b.items(), key=lambda kv: kv[1][1])[: len(self._b) - self.max_keys]:
                del self._b[k]


class FailureThrottle:
    """Locks a client address out after too many failed authentications inside a window (online guessing defence). Success clears the record."""

    def __init__(self, max_failures: int, window_seconds: int, *, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000):
        self.max, self.window, self.clock, self.max_keys = max_failures, window_seconds, clock, max_keys
        self._f: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _live(self, key: str, now: float) -> list[float]:
        live = [t for t in self._f.get(key, []) if now - t < self.window]
        if live:
            self._f[key] = live
        else:
            self._f.pop(key, None)
        return live

    def blocked(self, key: str) -> int:
        """Seconds until the address may try again; 0 if it is not locked out."""
        with self._lock:
            now = self.clock()
            live = self._live(key, now)
            return max(1, int(live[0] + self.window - now) + 1) if len(live) >= self.max else 0

    def failure(self, key: str) -> None:
        with self._lock:
            now = self.clock()
            self._live(key, now)
            self._f.setdefault(key, []).append(now)
            if len(self._f) > self.max_keys:
                for k in list(self._f)[: len(self._f) - self.max_keys]:
                    del self._f[k]

    def success(self, key: str) -> None:
        with self._lock:
            self._f.pop(key, None)


def bind_problem(host: str, *, allow_nonlocal: bool, tls: bool) -> str | None:
    """Why this bind address must be refused, or None. Loopback is always fine. A wildcard address (0.0.0.0, ::) is never allowed: it would listen on
    every interface. Anything else needs an explicit override, TLS, and must be a private (LAN) address, never a public one."""
    import ipaddress
    if host == "localhost":
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return f"{host!r} is not an IP address; bind a specific address"
    if ip.is_loopback:
        return None
    if ip.is_unspecified:
        return "wildcard addresses (0.0.0.0, ::) listen on every interface and are refused"
    if not allow_nonlocal:
        return "the API is local-only by default (use --allow-nonlocal with TLS for a private network address)"
    if not tls:
        return "a non-loopback bind needs TLS (--tls-certfile and --tls-keyfile): tokens must not cross a network in clear text"
    if ip.is_global or not ip.is_private:
        return "public addresses are refused: this API is not meant to be exposed publicly"
    return None
