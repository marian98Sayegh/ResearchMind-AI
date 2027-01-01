"""Stage 10 building blocks: strict configuration, rate limiting, failed-login lockout, Host checking. Pure: no network, no database, injected clocks."""
from datetime import datetime, timedelta, timezone
import pytest
from backend.researchmind.api import _authenticate, parse_token_hashes, token_hash
from backend.researchmind.security import ApiConfig, ConfigError, FailureThrottle, RateLimiter, host_allowed, parse_hosts, parse_origins


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ---- configuration is strict
@pytest.mark.parametrize("bad", ["*", "null", "https://dash.example/app", "https://dash.example/", "http://dash.example", "ftp://x.example", "https://*.example", "dash.example", "https://a b"])
def test_dangerous_or_malformed_cors_origins_are_refused(bad):
    with pytest.raises(ConfigError):
        parse_origins(bad)


def test_exact_origins_are_accepted_and_plain_http_only_for_loopback():
    assert parse_origins("https://dash.example, http://localhost:5173,http://127.0.0.1:3000, https://dash.example") == \
        ("https://dash.example", "http://localhost:5173", "http://127.0.0.1:3000")
    assert parse_origins("") == () and parse_origins(None) == ()


def test_hosts_default_to_loopback_and_reject_wildcards():
    assert parse_hosts(None) == ("127.0.0.1", "localhost", "[::1]")
    for bad in ("*", "*.example.com", "a.example/b"):
        with pytest.raises(ConfigError):
            parse_hosts(bad)


def test_config_defaults_are_the_safe_ones_and_env_values_are_validated():
    c = ApiConfig()
    assert c.cors_origins == () and c.hsts is False and c.allowed_hosts == ("127.0.0.1", "localhost", "[::1]")
    e = ApiConfig.from_env({"RM_API_CORS_ORIGINS": "http://localhost:5173", "RM_API_RATE_USER_PER_MIN": "30"})
    assert e.cors_origins == ("http://localhost:5173",) and e.rate_user_per_min == 30
    for env in ({"RM_API_RATE_IP_PER_MIN": "0"}, {"RM_API_CORS_ORIGINS": "*"}, {"RM_API_ALLOWED_HOSTS": "*"}):
        with pytest.raises(ConfigError):
            ApiConfig.from_env(env)


@pytest.mark.parametrize("header, ok", [("127.0.0.1", True), ("127.0.0.1:8765", True), ("LOCALHOST:8765", True), ("[::1]:8765", True), ("[::1]", True),
                                        ("evil.example", False), ("127.0.0.1.evil.example", False), ("localhost.evil.example:80", False), ("", False), (None, False)])
def test_host_header_checking(header, ok):
    assert host_allowed(header, ("127.0.0.1", "localhost", "[::1]")) is ok


# ---- rate limiting
def test_token_bucket_allows_a_burst_then_blocks_then_refills():
    clock = Clock()
    rl = RateLimiter(6, clock=clock)  # 6 per minute = one per 10 s
    assert [rl.allow("a")[0] for _ in range(6)] == [True] * 6
    ok, wait = rl.allow("a")
    assert not ok and 1 <= wait <= 11
    clock.t += 10
    assert rl.allow("a")[0] and not rl.allow("a")[0]
    assert rl.allow("b")[0]  # keys are independent
    clock.t += 600
    assert [rl.allow("a")[0] for _ in range(6)] == [True] * 6 and not rl.allow("a")[0]  # refill never exceeds the burst size


def test_rate_limiter_memory_is_bounded():
    rl = RateLimiter(60, max_keys=50, clock=Clock())
    for i in range(500):
        rl.allow(f"k{i}")
    assert len(rl._b) <= 51


# ---- failed-login lockout
def test_repeated_failures_lock_an_address_out_until_the_window_passes():
    clock = Clock()
    t = FailureThrottle(3, 300, clock=clock)
    for _ in range(2):
        t.failure("1.2.3.4")
    assert t.blocked("1.2.3.4") == 0
    t.failure("1.2.3.4")
    assert 0 < t.blocked("1.2.3.4") <= 301 and t.blocked("5.6.7.8") == 0
    clock.t += 301
    assert t.blocked("1.2.3.4") == 0


def test_a_successful_login_clears_the_failures():
    t = FailureThrottle(3, 300, clock=Clock())
    t.failure("a"), t.failure("a")
    t.success("a")
    t.failure("a"), t.failure("a")
    assert t.blocked("a") == 0


# ---- token expiry and rotation
def test_tokens_can_expire_and_several_hashes_can_coexist_for_rotation():
    old, new = "old-token-" + "o" * 30, "new-token-" + "n" * 30
    today = datetime.now(timezone.utc).date()  # the code compares against the UTC date, so the test must too (the local date differs for hours every day)
    yesterday, tomorrow = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()
    hashes = parse_token_hashes(f"alice:{token_hash(old)}:{yesterday},alice:{token_hash(new)}:{tomorrow},bob:{token_hash('b' * 40)}")
    assert _authenticate(hashes, f"Bearer {old}") is None                    # expired
    assert _authenticate(hashes, f"Bearer {new}").user_id == "alice"         # rotated-in
    assert _authenticate(hashes, f"Bearer {'b' * 40}").user_id == "bob"      # no expiry
    for bad in (f"a:{token_hash('x')}:2026-13-45", f"a:{token_hash('x')}:soon"):
        with pytest.raises(ValueError):
            parse_token_hashes(bad)


# ---- bind policy: never public, never a wildcard
@pytest.mark.parametrize("host, allow, tls, refused", [
    ("127.0.0.1", False, False, False), ("::1", False, False, False), ("localhost", False, False, False),
    ("0.0.0.0", True, True, True), ("::", True, True, True),                    # wildcard: always refused
    ("192.168.1.20", False, True, True),                                        # LAN needs the explicit override
    ("192.168.1.20", True, False, True),                                        # ...and TLS
    ("192.168.1.20", True, True, False),
    ("8.8.8.8", True, True, True),                                          # public address: refused even with everything set
    ("example.com", True, True, True)])
def test_bind_policy(host, allow, tls, refused):
    from backend.researchmind.security import bind_problem
    assert (bind_problem(host, allow_nonlocal=allow, tls=tls) is not None) is refused


def test_the_committed_openapi_contract_is_up_to_date():
    import json
    from pathlib import Path
    from backend.researchmind.api import openapi_schema
    committed = json.loads((Path(__file__).resolve().parents[2] / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(openapi_schema())), "run: python scripts/export_openapi.py"
    assert committed["security"] == [{"bearerAuth": []}, {"cookieAuth": []}] and committed["paths"]["/healthz"]["get"]["security"] == []
    assert all(any(p["name"] == "Idempotency-Key" for p in op["parameters"]) for path, item in committed["paths"].items() if not path.startswith("/v1/auth/") for m, op in item.items() if m == "post")
