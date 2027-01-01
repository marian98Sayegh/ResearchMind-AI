"""Stage 18: accounts, sessions and per-user isolation, end to end against a real (test) database. Time is injected, mail goes to an in-memory mailer
(outcome 'simulated': never reported as sent), and Argon2 runs with minimal cost so the suite stays fast (the production floor is unit-tested)."""
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import psycopg
import pytest
from argon2 import PasswordHasher, Type
from fastapi.testclient import TestClient
from backend.researchmind import mailer as mail
from backend.researchmind.accounts import Accounts, AccountError
from backend.researchmind.api import create_app, token_hash
from backend.researchmind.claim import ClaimRefused, claim_owner, phrase
from backend.researchmind.contracts import Plan
from backend.researchmind.controller import Principal
from backend.researchmind.routing import SecretStore, default_config
from backend.researchmind.security import ApiConfig, ConfigError
from .test_api import PLAN, TOK_A, TOK_B, HASHES, auth, fixture_pipeline
from .test_controller import ctl, dsn, q  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db
ORIGIN = "http://localhost:5173"
GOOD = "purple-otter-sings-quietly"
NEW_GOOD = "seven-green-lanterns-hum"
KEY = "sk-test-NOT-A-REAL-KEY-0123456789abcdef"
FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, type=Type.ID)


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def email(prefix="user"):
    return f"{prefix}-{uuid.uuid4().hex[:10]}@Example.com"


def token_from(msg) -> str:
    return re.search(r"token=([A-Za-z0-9_-]+)", msg.text).group(1)


class Env(SimpleNamespace):
    def accounts(self, **kw):
        return Accounts(self.dsn, self.mailer, clock=self.clock, hasher=FAST, **kw)

    def verified(self, addr=None, pw=GOOD, name="Test User") -> str:
        addr = addr or email()
        self.accts.register(addr, pw, name)
        self.accts.verify_email(token_from(self.mailer.last(addr, "verify_email")))
        return addr


@pytest.fixture
def env(ctl, dsn, tmp_path):
    clock, mailer = Clock(), mail.MemoryMailer()
    e = Env(ctl=ctl, dsn=dsn, clock=clock, mailer=mailer, tmp=tmp_path, keys=SecretStore(tmp_path / "keys.json", env={}))
    e.accts = e.accounts()
    return e


def build_app(env, accts=None, tokens=True, scheduler=None, **cfg):
    return create_app(env.ctl, token_hashes=HASHES if tokens else {}, accounts=accts or env.accts, pipeline_factory=lambda: fixture_pipeline(env.ctl),
                      config=ApiConfig(cors_origins=(ORIGIN,), **cfg), secrets=env.keys, scheduler_tokens=scheduler or {})


class Browser:
    """A cookie-keeping client that behaves like the dashboard: sends Origin, and the CSRF token on writes once signed in."""

    def __init__(self, app, base="http://127.0.0.1:8765"):
        self.c, self.csrf, self.app = TestClient(app, base_url=base), None, app

    def h(self, key=None, origin=ORIGIN, csrf=True):
        h = {"Origin": origin} if origin else {}
        if csrf and self.csrf:
            h["X-CSRF-Token"] = self.csrf
        if key:
            h["Idempotency-Key"] = key
        return h

    def post(self, path, json=None, key=None, **kw):
        return self.c.post(path, json=json, headers=kw.pop("headers", None) or self.h(key), **kw)

    def get(self, path, **kw):
        return self.c.get(path, headers=kw.pop("headers", None) or {"Origin": ORIGIN}, **kw)

    def login(self, addr, pw=GOOD):
        r = self.post("/v1/auth/login", {"email": addr, "password": pw})
        if r.status_code == 200:
            self.csrf = r.json()["csrf_token"]
        return r


def signed_in(env, app=None, addr=None, pw=GOOD) -> tuple[Browser, str]:
    addr = env.verified(addr, pw)
    b = Browser(app or build_app(env))
    assert b.login(addr, pw).status_code == 200
    return b, addr


# ================================================================ database guarantees
def test_email_uniqueness_ignores_case_and_is_enforced_by_postgresql_itself(dsn):
    h = FAST.hash(GOOD)
    a = email("dup")
    q(dsn, "INSERT INTO users (email, password_hash) VALUES (%s, %s)", (a, h))
    with pytest.raises(psycopg.errors.UniqueViolation):
        q(dsn, "INSERT INTO users (email, password_hash) VALUES (%s, %s)", (a.lower(), h))
    with pytest.raises(psycopg.errors.UniqueViolation):
        q(dsn, "INSERT INTO users (email, password_hash) VALUES (%s, %s)", (a.upper(), h))


def test_postgresql_refuses_anything_but_an_argon2id_hash_a_malformed_address_and_an_unverified_active_account(dsn):
    for bad in ("hunter2", "$2b$12$abcdefghijklmnopqrstuuabcdefghijklmnopqrstuvwxyz0123456", "$argon2i$v=19$m=8,t=1,p=1$x$y"):
        with pytest.raises(psycopg.errors.CheckViolation):
            q(dsn, "INSERT INTO users (email, password_hash) VALUES (%s, %s)", (email(), bad))
    for addr in ("no-at-sign.example.com", " leading@example.test", "has space@example.test", "x@"):
        with pytest.raises(psycopg.errors.CheckViolation):
            q(dsn, "INSERT INTO users (email, password_hash) VALUES (%s, %s)", (addr, FAST.hash(GOOD)))
    with pytest.raises(psycopg.errors.CheckViolation):
        q(dsn, "INSERT INTO users (email, password_hash, status) VALUES (%s, %s, 'active')", (email(), FAST.hash(GOOD)))  # active needs a verified mailbox


def test_a_used_token_cannot_be_reused_and_the_audit_log_is_append_only(env):
    addr = env.verified()
    uid = q(env.dsn, "SELECT user_id FROM users WHERE email_key = lower(%s)", (addr,))[0]["user_id"]
    with pytest.raises(psycopg.errors.CheckViolation):
        q(env.dsn, "UPDATE auth_tokens SET used_at = NULL WHERE user_id = %s", (uid,))
    with pytest.raises(psycopg.errors.CheckViolation):
        q(env.dsn, "UPDATE auth_events SET kind = 'x' WHERE user_id = %s", (uid,))
    with pytest.raises(psycopg.errors.CheckViolation):
        q(env.dsn, "DELETE FROM auth_events WHERE user_id = %s", (uid,))


# ================================================================ registration, duplicates, concurrency
def test_registration_creates_a_pending_account_and_mails_a_link_not_a_session(env):
    addr = email()
    env.accts.register(addr, GOOD, "Ada")
    row = q(env.dsn, "SELECT status, email_verified_at, password_hash FROM users WHERE email_key = lower(%s)", (addr,))[0]
    assert row["status"] == "pending" and row["email_verified_at"] is None
    msg = env.mailer.last(addr, "verify_email")
    assert msg and "/#/verify-email?token=" in msg.text and "expires in 24 hours" in msg.text
    assert row["password_hash"].startswith("$argon2id$") and GOOD not in row["password_hash"]


def test_duplicate_registration_creates_one_account_and_answers_identically(env):
    b = Browser(build_app(env))
    addr = email("Dup")
    first = b.post("/v1/auth/register", {"email": addr, "password": GOOD})
    again = b.post("/v1/auth/register", {"email": addr.upper(), "password": "another-long-passphrase"})  # different case, different password
    assert (first.status_code, again.status_code) == (202, 202) and first.json() == again.json()
    assert q(env.dsn, "SELECT count(*) AS n FROM users WHERE email_key = lower(%s)", (addr,))[0]["n"] == 1
    env.accts.verify_email(token_from(env.mailer.last(addr, "verify_email")))
    assert b.login(addr, GOOD).status_code == 200            # the first password won; the second attempt changed nothing
    assert b.login(addr, "another-long-passphrase").status_code == 401


def test_registering_an_address_that_is_already_active_mails_its_owner_instead_of_telling_the_requester(env):
    addr = env.verified()
    before = len(env.mailer.sent)
    r = Browser(build_app(env)).post("/v1/auth/register", {"email": addr, "password": "totally-different-pass"})
    assert r.status_code == 202 and "already" not in r.text.lower() and "exists" not in r.text.lower()
    notice = env.mailer.sent[before]
    assert (notice.to, notice.purpose) == (addr, "account_exists") and "link" not in notice.text.lower().replace("sign in", "")


def test_concurrent_registration_of_one_address_yields_exactly_one_account_and_one_live_link(env):
    addr = email("race")
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: env.accts.register(addr.upper() if i % 2 else addr, GOOD), range(8)))
    assert q(env.dsn, "SELECT count(*) AS n FROM users WHERE email_key = lower(%s)", (addr,))[0]["n"] == 1
    live = q(env.dsn, "SELECT count(*) AS n FROM auth_tokens t JOIN users u USING (user_id) WHERE u.email_key = lower(%s) AND t.used_at IS NULL", (addr,))[0]["n"]
    assert live == 1                                           # re-registration inside the resend interval does not stack links


def test_invalid_input_is_refused_before_anything_is_stored(env):
    b = Browser(build_app(env))
    assert b.post("/v1/auth/register", {"email": "not-an-email", "password": GOOD}).json() == {"error": "invalid_email"}
    weak = b.post("/v1/auth/register", {"email": email(), "password": "short"})
    assert (weak.status_code, weak.json()) == (422, {"error": "weak_password", "reason": "too_short"})
    assert q(env.dsn, "SELECT count(*) AS n FROM users WHERE email_key = 'not-an-email'")[0]["n"] == 0


# ================================================================ mailbox verification
def test_an_unverified_account_cannot_sign_in_and_a_stranger_learns_nothing_from_the_error(env):
    b = Browser(build_app(env))
    addr = email()
    env.accts.register(addr, GOOD)
    unverified = b.login(addr, GOOD)
    assert (unverified.status_code, unverified.json()) == (403, {"error": "email_not_verified"}) and "set-cookie" not in unverified.headers
    wrong, unknown = b.login(addr, "not-the-password-xx"), b.login(email("ghost"), GOOD)
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json() == {"error": "invalid_credentials"}  # no enumeration
    assert b.get("/v1/projects").status_code == 401


def test_the_link_activates_the_account_once_and_only_once(env):
    addr = email()
    env.accts.register(addr, GOOD)
    tok = token_from(env.mailer.last(addr, "verify_email"))
    b = Browser(build_app(env))
    assert b.post("/v1/auth/verify-email", {"token": tok}).json()["status"] == "verified"
    row = q(env.dsn, "SELECT status, email_verified_at FROM users WHERE email_key = lower(%s)", (addr,))[0]
    assert row["status"] == "active" and row["email_verified_at"] is not None
    again = b.post("/v1/auth/verify-email", {"token": tok})
    assert (again.status_code, again.json()) == (400, {"error": "invalid_or_expired_token"})
    assert b.post("/v1/auth/verify-email", {"token": "x" * 43}).json() == {"error": "invalid_or_expired_token"}


def test_a_verification_link_expires_after_24_hours(env):
    addr = email()
    env.accts.register(addr, GOOD)
    tok = token_from(env.mailer.last(addr, "verify_email"))
    env.clock.advance(hours=24, minutes=1)
    with pytest.raises(AccountError) as e:
        env.accts.verify_email(tok)
    assert e.value.code == "invalid_or_expired_token"
    assert q(env.dsn, "SELECT status FROM users WHERE email_key = lower(%s)", (addr,))[0]["status"] == "pending"


def test_concurrent_use_of_one_token_succeeds_exactly_once(env):
    addr = email()
    env.accts.register(addr, GOOD)
    tok, ok, bad = token_from(env.mailer.last(addr, "verify_email")), [], []

    def use(_):
        try:
            env.accts.verify_email(tok)
            ok.append(1)
        except AccountError:
            bad.append(1)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(use, range(8)))
    assert (len(ok), len(bad)) == (1, 7)


def test_resending_replaces_the_old_link_and_is_rate_limited_by_interval(env):
    addr = email()
    env.accts.register(addr, GOOD)
    first = token_from(env.mailer.last(addr, "verify_email"))
    n = len(env.mailer.sent)
    env.accts.resend_verification(addr)
    assert len(env.mailer.sent) == n                           # too soon: nothing new is sent, the first link still works
    env.clock.advance(seconds=61)
    env.accts.resend_verification(addr)
    second = token_from(env.mailer.last(addr, "verify_email"))
    assert len(env.mailer.sent) == n + 1 and second != first
    with pytest.raises(AccountError):
        env.accts.verify_email(first)                          # superseded
    env.accts.verify_email(second)


def test_tokens_and_session_ids_are_stored_only_as_hashes(env):
    addr = env.verified()
    tok = token_from(env.mailer.last(addr, "verify_email"))
    b = Browser(build_app(env))
    b.login(addr)
    cookie = b.c.cookies.get("rm_session")
    dump = " ".join(str(r) for t in ("auth_tokens", "sessions", "users", "email_log", "auth_events") for r in q(env.dsn, f"SELECT * FROM {t}"))
    for secret in (tok, cookie, GOOD, b.csrf):
        assert secret and secret not in dump
    assert len(q(env.dsn, "SELECT 1 FROM sessions WHERE session_hash = encode(sha256(%s::bytea), 'hex')", (cookie.encode(),))) == 1


# ================================================================ passwords never leak
def test_plaintext_passwords_and_tokens_never_reach_a_log_or_a_response(env, caplog):
    caplog.set_level(logging.DEBUG)
    b = Browser(build_app(env))
    addr = email()
    r1 = b.post("/v1/auth/register", {"email": addr, "password": GOOD})
    tok = token_from(env.mailer.last(addr, "verify_email"))
    r2 = b.post("/v1/auth/verify-email", {"token": tok})
    r3 = b.login(addr, GOOD)
    r4 = b.login(addr, "wrong-password-attempt")
    r5 = b.post("/v1/auth/password-reset/request", {"email": addr})
    r6 = b.post("/v1/auth/register", {"email": email(), "password": 12345})  # a validation failure echoes nothing
    blob = caplog.text + "".join(r.text for r in (r1, r2, r3, r4, r5, r6))
    for secret in (GOOD, "wrong-password-attempt", tok, b.c.cookies.get("rm_session")):
        assert secret not in blob


# ================================================================ sessions, cookies, CSRF
def test_login_sets_an_httponly_strict_cookie_and_a_fresh_session_each_time(env):
    addr = env.verified()
    b = Browser(build_app(env))
    r = b.login(addr)
    sc = r.headers["set-cookie"]
    assert sc.startswith("rm_session=") and "HttpOnly" in sc and "SameSite=strict" in sc and "Path=/" in sc and "Max-Age=" in sc and "Secure" not in sc  # plain http: loopback only
    assert set(r.json()) == {"user", "csrf_token", "expires_at"} and r.json()["user"]["email"] == addr and "password" not in r.text
    first = b.c.cookies.get("rm_session")
    b.c.cookies.set("rm_session", "attacker-chosen-session-id", domain="127.0.0.1")        # fixation attempt: a planted id is ignored and replaced
    b.login(addr)
    assert b.c.cookies.get("rm_session") not in (first, "attacker-chosen-session-id")
    assert b.get("/v1/projects").status_code == 200


def test_production_cookies_are_secure_and_host_prefixed_and_loopback_only_is_enforced_without_them(env):
    addr = env.verified()
    app = build_app(env, secure_cookies=True)
    b = Browser(app, base="https://127.0.0.1:8765")
    sc = b.login(addr).headers["set-cookie"]
    assert sc.startswith("__Host-rm_session=") and "Secure" in sc and "HttpOnly" in sc and "Path=/" in sc and "Domain" not in sc
    assert b.get("/v1/projects").status_code == 200
    with pytest.raises(ConfigError):
        build_app(env, allowed_hosts=("research.example.org",))        # a public host on plain cookies is refused at start-up
    with pytest.raises(ConfigError):
        create_app(env.ctl, token_hashes=HASHES, accounts=env.accts, config=ApiConfig(cors_origins=("https://app.example.org",)))
    build_app(env, allowed_hosts=("research.example.org",), secure_cookies=True)


def test_writes_with_a_cookie_need_the_csrf_token_and_an_allowed_origin(env):
    b, _ = signed_in(env)
    body = {"title": "T", "plan": PLAN}
    ok = b.post("/v1/projects", body, key="create-" + uuid.uuid4().hex)
    assert ok.status_code == 201
    for headers in ({"Origin": ORIGIN, "Idempotency-Key": "k-" + uuid.uuid4().hex},                                   # no token
                    {"Origin": ORIGIN, "X-CSRF-Token": "0" * 64, "Idempotency-Key": "k-" + uuid.uuid4().hex},         # wrong token
                    {"X-CSRF-Token": b.csrf, "Idempotency-Key": "k-" + uuid.uuid4().hex},                              # no Origin
                    {"Origin": "https://evil.example", "X-CSRF-Token": b.csrf, "Idempotency-Key": "k-" + uuid.uuid4().hex}):  # another site
        r = b.c.post("/v1/projects", json=body, headers=headers)
        assert (r.status_code, r.json()) == (403, {"error": "csrf_failed"}), headers
    assert b.get("/v1/projects").status_code == 200                                                                    # reads need no token


def test_a_stolen_csrf_token_is_useless_without_the_session_and_vice_versa(env):
    b1, _ = signed_in(env)
    b2, _ = signed_in(env)
    r = b2.c.post("/v1/projects", json={"title": "T", "plan": PLAN}, headers={"Origin": ORIGIN, "X-CSRF-Token": b1.csrf, "Idempotency-Key": "k-" + uuid.uuid4().hex})
    assert r.status_code == 403
    anonymous = TestClient(build_app(env), base_url="http://127.0.0.1:8765")
    assert anonymous.post("/v1/projects", json={"title": "T", "plan": PLAN}, headers={"Origin": ORIGIN, "X-CSRF-Token": b1.csrf, "Idempotency-Key": "k-" + uuid.uuid4().hex}).status_code == 401


def test_session_endpoint_reports_state_and_hands_the_csrf_token_only_to_an_allowed_origin(env):
    addr = env.verified()
    b = Browser(build_app(env))
    anon = b.get("/v1/auth/session").json()
    assert anon["authenticated"] is False and anon["mail_mode"] == "local_test" and "csrf_token" not in {k for k, v in anon.items() if v}
    b.login(addr)
    me = b.get("/v1/auth/session").json()
    assert me["authenticated"] and me["user"]["email"] == addr and me["csrf_token"] == b.csrf
    assert b.c.get("/v1/auth/session", headers={"Origin": "https://evil.example"}).json()["authenticated"] is False


def test_logout_revokes_the_session_server_side_so_a_copied_cookie_stops_working(env):
    addr = env.verified()
    b = Browser(build_app(env))
    b.login(addr)
    stolen = b.c.cookies.get("rm_session")
    assert b.post("/v1/auth/logout").status_code == 204
    assert q(env.dsn, "SELECT count(*) AS n FROM sessions WHERE revoked_at IS NULL AND user_id = (SELECT user_id FROM users WHERE email_key = lower(%s))", (addr,))[0]["n"] == 0
    replay = TestClient(b.app, base_url="http://127.0.0.1:8765", cookies={"rm_session": stolen})
    assert replay.get("/v1/projects", headers={"Origin": ORIGIN}).status_code == 401


def test_sessions_expire_when_idle_and_at_an_absolute_limit(env):
    addr = env.verified()
    b = Browser(build_app(env))
    b.login(addr)
    env.clock.advance(hours=7)
    assert b.get("/v1/projects").status_code == 200            # activity inside the window extends it
    env.clock.advance(hours=9)
    assert b.get("/v1/projects").status_code == 401            # idle for more than 8 hours
    short = env.accounts(session_absolute=timedelta(hours=20))
    b2 = Browser(build_app(env, accts=short))
    b2.login(addr)
    for _ in range(3):
        env.clock.advance(hours=7)                             # always active, never idle...
        alive = b2.get("/v1/projects").status_code
    assert alive == 401                                        # ...but the absolute limit (20 h) still ends it


def test_a_disabled_account_loses_access_at_once(env):
    b, addr = signed_in(env)
    assert b.get("/v1/projects").status_code == 200
    q(env.dsn, "UPDATE users SET status = 'disabled' WHERE email_key = lower(%s)", (addr,))
    assert b.get("/v1/projects").status_code == 401
    assert Browser(b.app).login(addr).status_code == 401


# ================================================================ rate limiting
def test_repeated_wrong_passwords_lock_that_account_for_a_while_even_for_the_right_password(env):
    addr = env.verified()
    b = Browser(build_app(env, account_fail_max=3, auth_max_failures=50))
    assert [b.login(addr, "wrong-password-xx").status_code for _ in range(3)] == [401, 401, 401]
    locked = b.login(addr, GOOD)
    assert locked.status_code == 429 and locked.headers["retry-after"] and "set-cookie" not in locked.headers


def test_one_address_cannot_hammer_sign_up_and_reset(env):
    b = Browser(build_app(env, rate_auth_per_min=4))
    codes = [b.post("/v1/auth/password-reset/request", {"email": email()}).status_code for _ in range(6)]
    assert codes[:4] == [202] * 4 and codes[4:] == [429, 429]


def test_reset_and_resend_mail_is_capped_per_address_without_revealing_anything(env):
    addr = env.verified()
    b = Browser(build_app(env, rate_auth_per_min=100))
    for _ in range(8):
        assert b.post("/v1/auth/password-reset/request", {"email": addr}).status_code == 202
        env.clock.advance(minutes=2)
    assert len([m for m in env.mailer.sent if m.to == addr and m.purpose == "reset_password"]) <= 5


# ================================================================ password reset and change
def test_password_reset_is_single_use_expires_signs_everyone_out_and_does_not_reveal_accounts(env):
    addr = env.verified()
    b, other = Browser(build_app(env)), Browser(build_app(env))
    b.login(addr)
    known, unknown = b.post("/v1/auth/password-reset/request", {"email": addr}), other.post("/v1/auth/password-reset/request", {"email": email("ghost")})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    assert not [m for m in env.mailer.sent if m.purpose == "reset_password" and m.to != addr]
    tok = token_from(env.mailer.last(addr, "reset_password"))
    weak = other.post("/v1/auth/password-reset/confirm", {"token": tok, "new_password": "short"})
    assert weak.status_code == 422                                             # a rejected password does not burn the link
    done = other.post("/v1/auth/password-reset/confirm", {"token": tok, "new_password": NEW_GOOD})
    assert done.status_code == 200 and env.mailer.last(addr, "password_changed")
    assert other.post("/v1/auth/password-reset/confirm", {"token": tok, "new_password": "yet-another-passphrase"}).status_code == 400   # single use
    assert b.get("/v1/projects").status_code == 401                            # the old session was revoked
    assert other.login(addr, GOOD).status_code == 401 and other.login(addr, NEW_GOOD).status_code == 200


def test_a_reset_link_expires_after_one_hour(env):
    addr = env.verified()
    env.accts.request_reset(addr)
    tok = token_from(env.mailer.last(addr, "reset_password"))
    env.clock.advance(minutes=61)
    with pytest.raises(AccountError) as e:
        env.accts.reset_password(tok, NEW_GOOD)
    assert e.value.code == "invalid_or_expired_token"
    env.accts.login(addr, GOOD)                                                 # the old password still works


def test_reset_for_an_unverified_account_sends_the_verification_link_instead(env):
    addr = email()
    env.accts.register(addr, GOOD)
    env.clock.advance(seconds=61)
    env.accts.request_reset(addr)
    assert env.mailer.last(addr, "verify_email") and not env.mailer.last(addr, "reset_password")


def test_changing_the_password_needs_the_current_one_and_ends_the_other_sessions(env):
    addr = env.verified()
    app = build_app(env)
    a, other = Browser(app), Browser(app)
    a.login(addr)
    other.login(addr)
    assert a.post("/v1/auth/change-password", {"current_password": "wrong-password-xx", "new_password": NEW_GOOD}).status_code == 401
    assert a.post("/v1/auth/change-password", {"current_password": GOOD, "new_password": "short"}).status_code == 422
    assert a.post("/v1/auth/change-password", {"current_password": GOOD, "new_password": NEW_GOOD}).status_code == 200
    assert a.get("/v1/projects").status_code == 200 and other.get("/v1/projects").status_code == 401
    assert Browser(app).login(addr, GOOD).status_code == 401 and Browser(app).login(addr, NEW_GOOD).status_code == 200


def test_the_stored_hash_is_upgraded_when_the_argon2_parameters_are_raised(env):
    addr = env.verified()
    stronger = Accounts(env.dsn, env.mailer, clock=env.clock, hasher=PasswordHasher(time_cost=2, memory_cost=16, parallelism=1, type=Type.ID))
    before = q(env.dsn, "SELECT password_hash FROM users WHERE email_key = lower(%s)", (addr,))[0]["password_hash"]
    stronger.login(addr, GOOD)
    after = q(env.dsn, "SELECT password_hash FROM users WHERE email_key = lower(%s)", (addr,))[0]["password_hash"]
    assert before != after and "m=16,t=2" in after and after.startswith("$argon2id$")


# ================================================================ e-mail honesty
def test_local_test_mode_is_labelled_simulated_everywhere_and_never_claims_a_send(env):
    b = Browser(build_app(env))
    addr = email()
    r = b.post("/v1/auth/register", {"email": addr, "password": GOOD}).json()
    assert (r["mail_mode"], r["simulated"]) == ("local_test", True) and "no email was sent" in r["note"].lower()
    assert q(env.dsn, "SELECT mode, outcome FROM email_log ORDER BY email_id DESC LIMIT 1") == [{"mode": "local_test", "outcome": "simulated"}]


def test_real_delivery_reports_sent_only_from_the_mailer_and_a_failure_is_an_error_not_a_success(env):
    class Fake:
        mode, outcome = "smtp", "sent"
        sent = []

        def send(self, msg):
            self.sent.append(msg)
            return mail.Delivery("smtp", self.outcome, None if self.outcome == "sent" else "OSError")
    fake = Fake()
    b = Browser(build_app(env, accts=Accounts(env.dsn, fake, clock=env.clock, hasher=FAST)))
    ok = b.post("/v1/auth/register", {"email": email(), "password": GOOD}).json()
    assert ok["simulated"] is False and ok["mail_mode"] == "smtp" and "handed to the mail server" in ok["note"] and "no email was sent" not in ok["note"].lower()
    assert q(env.dsn, "SELECT mode, outcome FROM email_log ORDER BY email_id DESC LIMIT 1") == [{"mode": "smtp", "outcome": "sent"}]
    fake.outcome = "failed"
    bad = b.post("/v1/auth/register", {"email": email(), "password": GOOD})
    assert (bad.status_code, bad.json()) == (503, {"error": "email_delivery_failed"})
    assert q(env.dsn, "SELECT outcome, error_class FROM email_log ORDER BY email_id DESC LIMIT 1") == [{"outcome": "failed", "error_class": "OSError"}]


def test_the_https_mail_mode_is_logged_and_a_failed_send_is_an_honest_503_with_the_cause_class_only(env):
    class Api:
        mode = "brevo_api"
        outcome = "sent"

        def send(self, msg):
            return mail.Delivery("brevo_api", self.outcome, None if self.outcome == "sent" else "Http401")
    api = Api()
    b = Browser(build_app(env, accts=Accounts(env.dsn, api, clock=env.clock, hasher=FAST)))
    ok = b.post("/v1/auth/register", {"email": email(), "password": GOOD}).json()
    assert ok["mail_mode"] == "brevo_api" and ok["simulated"] is False
    assert q(env.dsn, "SELECT mode, outcome FROM email_log ORDER BY email_id DESC LIMIT 1") == [{"mode": "brevo_api", "outcome": "sent"}]
    api.outcome = "failed"
    bad = b.post("/v1/auth/register", {"email": email(), "password": GOOD})
    assert (bad.status_code, bad.json()) == (503, {"error": "email_delivery_failed"})
    assert q(env.dsn, "SELECT mode, outcome, error_class FROM email_log ORDER BY email_id DESC LIMIT 1") == [{"mode": "brevo_api", "outcome": "failed", "error_class": "Http401"}]


def test_with_accounts_disabled_the_account_endpoints_answer_503_and_tokens_still_work(ctl):
    c = TestClient(create_app(ctl, token_hashes=HASHES), base_url="http://127.0.0.1:8765")
    assert c.post("/v1/auth/login", json={"email": "a@b.example.test", "password": "x"}).json() == {"error": "accounts_disabled"}
    assert c.get("/v1/auth/session").json() == {"authenticated": False, "user": None, "csrf_token": None, "expires_at": None, "mail_mode": None}
    assert c.get("/v1/projects", headers=auth(TOK_A)).status_code == 200


# ================================================================ ownership and cross-user isolation
def make_owned_project(b: Browser, run: bool = False):
    pid = b.post("/v1/projects", {"title": "Private", "plan": PLAN}, key="create-" + uuid.uuid4().hex).json()["project_id"]
    assert b.post(f"/v1/projects/{pid}/plan-versions/1/decision", {"approve": True}, key="approve-" + uuid.uuid4().hex).status_code == 200
    if run:
        assert b.post(f"/v1/projects/{pid}/runs", key="run-" + uuid.uuid4().hex).status_code == 202
        assert b.app.state.executor.wait_idle(60)
    return pid


def routes_for(pid, run_id, claim_id):
    return [("get", f"/v1/projects/{pid}", None), ("get", f"/v1/projects/{pid}/plan-versions", None), ("post", f"/v1/projects/{pid}/plan-versions", PLAN),
            ("post", f"/v1/projects/{pid}/plan-versions/1/decision", {"approve": False}), ("get", f"/v1/projects/{pid}/routing", None),
            ("post", f"/v1/projects/{pid}/routing", default_config().model_dump(mode="json")),
            ("post", f"/v1/projects/{pid}/routing/1/decision", {"approve": False}), ("get", f"/v1/projects/{pid}/eligibility", None),
            ("get", f"/v1/projects/{pid}/runs", None), ("post", f"/v1/projects/{pid}/runs", None), ("get", f"/v1/projects/{pid}/runs/{run_id}", None),
            ("get", f"/v1/projects/{pid}/activity", None), ("get", f"/v1/projects/{pid}/claims/{claim_id}", None),
            ("get", f"/v1/projects/{pid}/contradictions", None), ("get", f"/v1/projects/{pid}/reports/latest", None), ("get", f"/v1/projects/{pid}/metrics", None)]


def test_every_project_endpoint_hides_a_project_from_every_other_user_and_looks_exactly_like_a_missing_one(env):
    app = build_app(env)
    owner, _ = signed_in(env, app)
    intruder, _ = signed_in(env, app)
    pid = make_owned_project(owner, run=True)
    run_id = q(env.dsn, "SELECT run_id FROM runs WHERE project_id = %s", (pid,))[0]["run_id"]
    claim_id = q(env.dsn, "SELECT claim_id FROM claims WHERE project_id = %s LIMIT 1", (pid,))[0]["claim_id"]
    assert owner.get(f"/v1/projects/{pid}/reports/latest").status_code == 200 and owner.get(f"/v1/projects/{pid}/claims/{claim_id}").status_code == 200  # real data exists
    ghost = "00000000-0000-4000-8000-000000000000"
    ghost_run, ghost_claim = str(uuid.uuid4()), str(uuid.uuid4())
    for who in ("intruder-session", "other-token"):
        for (method, path, body), (_, gpath, _) in zip(routes_for(pid, run_id, claim_id), routes_for(ghost, ghost_run, ghost_claim)):
            if who == "intruder-session":
                call = lambda p: intruder.c.request(method, p, json=body, headers=intruder.h(key="x-" + uuid.uuid4().hex))
            else:
                call = lambda p: intruder.c.request(method, p, json=body, headers={**auth(TOK_B, "x-" + uuid.uuid4().hex)}, cookies={})
            got, missing = call(path), call(gpath)
            assert (got.status_code, got.json()) == (404, {"error": "not_found"}) == (missing.status_code, missing.json()), (who, method, path, got.text)
    assert intruder.get("/v1/projects").json() == {"projects": []} and [p["project_id"] for p in owner.get("/v1/projects").json()["projects"]] == [pid]
    assert q(env.dsn, "SELECT owner_id FROM projects WHERE project_id = %s", (pid,))[0]["owner_id"] == q(env.dsn, "SELECT user_id::text AS u FROM users WHERE email_key = lower(%s)", (owner.get('/v1/auth/session').json()["user"]["email"],))[0]["u"]
    # the owner is unaffected by all of that
    assert owner.get(f"/v1/projects/{pid}").status_code == 200


def test_unauthenticated_requests_reach_nothing(env):
    owner, _ = signed_in(env)
    pid = make_owned_project(owner)
    anon = TestClient(owner.app, base_url="http://127.0.0.1:8765")
    for path in (f"/v1/projects/{pid}", "/v1/projects", f"/v1/projects/{pid}/reports/latest", "/v1/providers"):
        assert anon.get(path, headers={"Origin": ORIGIN}).status_code == 401, path


def test_idempotency_keys_are_per_user_so_one_user_cannot_replay_anothers_answer(env):
    app = build_app(env)
    a, _ = signed_in(env, app)
    b, _ = signed_in(env, app)
    key = "shared-key-" + uuid.uuid4().hex
    pa = a.post("/v1/projects", {"title": "A's", "plan": PLAN}, key=key).json()["project_id"]
    rb = b.post("/v1/projects", {"title": "B's", "plan": PLAN}, key=key)
    assert rb.status_code == 201 and rb.json()["project_id"] != pa
    assert a.post("/v1/projects", {"title": "A's", "plan": PLAN}, key=key).json()["project_id"] == pa   # a's own replay still works


def test_provider_keys_are_per_account_never_readable_and_never_shared(env):
    env.keys.put("anthropic", KEY)                              # the server's own shared key (legacy slot)
    app = build_app(env)
    u1, _ = signed_in(env, app)
    u2, _ = signed_in(env, app)
    for u in (u1, u2):
        p = {x["name"]: x for x in u.get("/v1/providers").json()["providers"]}
        assert p["anthropic"]["configured"] is False and u.get("/v1/providers").json()["can_manage_keys"] is True   # shared keys are not an account's
    assert u1.c.put("/v1/providers/anthropic/key", json={"key": KEY}, headers=u1.h()).status_code == 204
    p1 = {x["name"]: x for x in u1.get("/v1/providers").json()["providers"]}["anthropic"]
    p2 = {x["name"]: x for x in u2.get("/v1/providers").json()["providers"]}["anthropic"]
    assert (p1["configured"], p1["key_source"], p2["configured"]) == (True, "stored", False)
    assert u2.c.delete("/v1/providers/anthropic/key", headers=u2.h()).status_code == 404       # nothing of u2's to delete: u1's key is untouched
    assert env.keys.has("anthropic", owner=next(iter(__import__("json").loads(env.keys.path.read_text())["users"])), shared=False)
    assert KEY not in u1.get("/v1/providers").text and KEY not in u1.get("/v1/auth/session").text            # a key can be replaced or removed, never read back
    token_view = {x["name"]: x for x in TestClient(app, base_url="http://127.0.0.1:8765").get("/v1/providers", headers=auth(TOK_A)).json()["providers"]}
    assert token_view["anthropic"]["configured"] is True                                          # legacy token callers keep the shared slot
    assert u1.c.delete("/v1/providers/anthropic/key", headers=u1.h()).status_code == 204


def test_a_bearer_token_user_and_an_account_user_never_share_projects(env):
    app = build_app(env)
    acct, _ = signed_in(env, app)
    pid = make_owned_project(acct)
    t = TestClient(app, base_url="http://127.0.0.1:8765")
    assert t.get(f"/v1/projects/{pid}", headers=auth(TOK_A)).status_code == 404
    legacy = t.post("/v1/projects", json={"title": "T", "plan": PLAN}, headers=auth(TOK_A, "legacy-" + uuid.uuid4().hex)).json()["project_id"]
    assert acct.get(f"/v1/projects/{legacy}").status_code == 404


def test_the_project_scoped_scheduler_credential_still_works_for_its_project_and_nothing_else(env):
    sched = "sched-" + "s" * 40
    b1, a1 = signed_in(env, build_app(env))
    uid = b1.get("/v1/auth/session").json()["user"]["user_id"]
    other, _ = signed_in(env, b1.app)
    mine, theirs = make_owned_project(b1), make_owned_project(other)
    app = build_app(env, scheduler={token_hash(sched): (uid, None, mine)})
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    h = {"Authorization": f"Bearer {sched}"}
    ok = c.get(f"/v1/projects/{mine}/eligibility", headers=h)
    assert ok.status_code == 200 and ok.json()["eligible"] is True
    for path in (f"/v1/projects/{mine}", f"/v1/projects/{mine}/reports/latest", "/v1/projects", "/v1/providers", f"/v1/projects/{theirs}/eligibility",
                 f"/v1/projects/{mine}/routing"):
        assert c.get(path, headers=h).status_code == 403, path
    assert c.post(f"/v1/projects/{mine}/plan-versions/1/decision", json={"approve": True}, headers={**h, "Idempotency-Key": "x" * 12}).status_code == 403
    assert c.get(f"/v1/projects/{theirs}/eligibility", headers={"Authorization": f"Bearer {sched}"}).json() == {"error": "forbidden_scope"}


# ================================================================ owner-account migration
def legacy_project(ctl) -> str:
    return str(ctl.create_project(Principal("owner"), "Legacy " + uuid.uuid4().hex[:6], Plan(**PLAN)))


def test_owner_migration_is_a_dry_run_by_default_and_needs_a_verified_account_and_the_typed_phrase(env):
    legacy = "legacy-" + uuid.uuid4().hex[:8]
    pid = str(env.ctl.create_project(Principal(legacy), "Mine", Plan(**PLAN)))
    unverified = email()
    env.accts.register(unverified, GOOD)
    with pytest.raises(ClaimRefused):
        claim_owner(env.dsn, legacy_owner=legacy, email=unverified)                 # a pending account (mailbox not proven) cannot receive projects
    with pytest.raises(ClaimRefused):
        claim_owner(env.dsn, legacy_owner=legacy, email=email("nobody"))
    addr = env.verified()
    plan = claim_owner(env.dsn, legacy_owner=legacy, email=addr)
    assert plan["applied"] is False and [p["project_id"] for p in plan["projects"]] == [pid] and plan["confirmation_phrase"] == phrase(legacy, addr, 1)
    assert q(env.dsn, "SELECT owner_id FROM projects WHERE project_id = %s", (pid,))[0]["owner_id"] == legacy        # the dry run changed nothing
    for wrong in (None, "yes", phrase(legacy, addr, 2), phrase("other", addr, 1)):
        with pytest.raises(ClaimRefused):
            claim_owner(env.dsn, legacy_owner=legacy, email=addr, apply=True, confirm=wrong)
    assert q(env.dsn, "SELECT owner_id FROM projects WHERE project_id = %s", (pid,))[0]["owner_id"] == legacy
    done = claim_owner(env.dsn, legacy_owner=legacy, email=addr, apply=True, confirm=plan["confirmation_phrase"])
    uid = done["target_user_id"]
    assert done["applied"] and q(env.dsn, "SELECT owner_id FROM projects WHERE project_id = %s", (pid,))[0]["owner_id"] == uid
    assert q(env.dsn, "SELECT detail->>'projects' AS n FROM auth_events WHERE kind = 'owner_claimed' AND user_id = %s", (uid,))[0]["n"] == "1"
    with pytest.raises(ClaimRefused):
        claim_owner(env.dsn, legacy_owner=legacy, email=addr, apply=True, confirm=plan["confirmation_phrase"])     # nothing left to move


def test_after_the_move_the_account_owns_the_project_and_the_scheduler_credential_follows_the_owner_id(env):
    legacy = "legacy-" + uuid.uuid4().hex[:8]
    pid = str(env.ctl.create_project(Principal(legacy), "Mine", Plan(**PLAN)))
    env.ctl.approve_plan(Principal(legacy), pid, 1, approve=True)
    addr = env.verified()
    uid = claim_owner(env.dsn, legacy_owner=legacy, email=addr, apply=True, confirm=phrase(legacy, addr, 1))["target_user_id"]
    b = Browser(build_app(env))
    b.login(addr)
    assert b.get(f"/v1/projects/{pid}").status_code == 200 and b.get(f"/v1/projects/{pid}/eligibility").json()["eligible"] is True
    assert env.ctl.schedule_eligibility(Principal(uid, scope=pid), pid)["eligible"] is True        # n8n's token, once its owner id is updated in .env
    with pytest.raises(Exception):
        env.ctl.project_status(Principal(legacy), pid)                                              # the old owner string no longer reaches it
    stranger, _ = signed_in(env, b.app)
    assert stranger.get(f"/v1/projects/{pid}").status_code == 404


def test_env_rewrite_changes_only_the_legacy_scheduler_entry_and_admin_list(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("claim_owner_script", __import__("pathlib").Path(__file__).resolve().parents[2] / "scripts" / "claim_owner.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    f = tmp_path / ".env"
    f.write_text(f"RM_DB_PASSWORD=pw\nRM_API_SCHEDULER_TOKENS=owner:{'a' * 64}:11111111-1111-4111-8111-111111111111:2027-12-28,bob:{'b' * 64}:22222222-2222-4222-8222-222222222222\n"
                 "RM_API_ADMIN_USERS=owner,bob\n", encoding="utf-8")
    changed = mod.update_env(f, "owner", "uid-123")
    text = f.read_text(encoding="utf-8")
    assert sorted(changed) == ["RM_API_ADMIN_USERS", "RM_API_SCHEDULER_TOKENS"] and (tmp_path / ".env.before-claim").exists()
    assert f"uid-123:{'a' * 64}:1111" in text and f"bob:{'b' * 64}:2222" in text and "RM_API_ADMIN_USERS=uid-123,bob" in text and "RM_DB_PASSWORD=pw" in text
