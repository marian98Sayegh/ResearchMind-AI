"""Stage 18 accounts: registration, mailbox verification, login, server-side sessions, password reset and change.

Rules this module keeps (each is exercised by tests/integration/test_accounts.py):
  * Passwords are hashed with Argon2id (a fresh random salt per hash). The plaintext exists only inside one function call: it is never stored,
    logged, returned or put in an exception. PostgreSQL itself rejects any stored password that is not an Argon2id hash.
  * An account stays 'pending' until its owner opens the one-time link mailed to the address. Pending accounts cannot sign in.
  * Verification and reset tokens are random, single-use and expire; only their SHA-256 is stored. Using one is a single atomic UPDATE, so two
    concurrent attempts can never both succeed.
  * Sessions are server-side rows (the cookie holds an opaque random id; only its hash is stored) with an idle and an absolute expiry.
    Logging in creates a new session id (no fixation); a password change or reset revokes the sessions.
  * Registering, resetting and resending answer the same way whether or not the address is known (no account enumeration). The address owner
    learns the truth by e-mail. Login runs a dummy hash when the address is unknown so timing does not reveal it either.
Time comes from an injectable clock, so expiry is tested without sleeping."""
from __future__ import annotations
import hashlib
import hmac
import re
import secrets
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from psycopg import errors as pg
from psycopg.types.json import Jsonb
from .mailer import Delivery, Mailer, Message, valid_address
from .repository import connect

MIN_PASSWORD, MAX_PASSWORD = 12, 128
_COMMON = {"password1234", "123456789012", "qwertyuiop12", "letmein12345", "iloveyou1234", "administrator", "welcome12345", "passwordpassword",
           "researchmind", "researchmind1", "researchmind12", "researchmind123", "changeme1234", "abcdefghijkl", "1q2w3e4r5t6y", "qwerty123456"}
OWASP_MIN = {"time_cost": 2, "memory_cost": 19456}  # KiB; the documented floor for Argon2id in production


class AccountError(Exception):
    """A refusal with a stable, safe code. The message is the code: no input value is ever put in it."""

    def __init__(self, code: str, status: int = 400, detail: str | None = None):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def make_hasher(env: Mapping[str, str] | None = None) -> PasswordHasher:
    """Argon2id with the RFC 9106 low-memory profile by default (t=3, m=64 MiB, p=4). Environment overrides may not go below the OWASP floor."""
    env = env or {}
    t, m, p = int(env.get("RM_ARGON2_TIME", 3)), int(env.get("RM_ARGON2_MEMORY_KIB", 65536)), int(env.get("RM_ARGON2_PARALLELISM", 4))
    if t < OWASP_MIN["time_cost"] or m < OWASP_MIN["memory_cost"] or p < 1:
        raise ValueError("Argon2id parameters are below the minimum for real use")
    return PasswordHasher(time_cost=t, memory_cost=m, parallelism=p, type=Type.ID)


def normalize_email(raw: str) -> str:
    return unicodedata.normalize("NFKC", raw or "").strip()


def password_problem(password: str, email: str = "") -> str | None:
    """A reason code, or None if the password is acceptable. Length over complexity rules (NIST SP 800-63B), plus the obvious refusals."""
    pw = unicodedata.normalize("NFKC", password or "")
    if len(pw) < MIN_PASSWORD:
        return "too_short"
    if len(pw) > MAX_PASSWORD:
        return "too_long"
    low = pw.lower()
    local = email.split("@")[0].lower()
    if low in _COMMON or len(set(low)) < 5 or (email and low == email.lower()) or (len(local) >= 4 and local in low and len(local) * 2 > len(low) - 2):
        return "too_common"
    return None


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_secret() -> str:
    return secrets.token_urlsafe(32)


@dataclass(frozen=True)
class User:
    user_id: str
    email: str
    display_name: str
    status: str


@dataclass(frozen=True)
class Session:
    session_hash: str
    user: User
    expires_at: datetime


@dataclass(frozen=True)
class LoginResult:
    session_token: str
    csrf_token: str  # derived from the session id with a server-side key; see csrf_for
    user: User
    expires_at: datetime


class Accounts:
    def __init__(self, dsn: str, mailer: Mailer, *, app_url: str = "http://localhost:5173", clock: Callable[[], datetime] = utcnow,
                 hasher: PasswordHasher | None = None, verify_ttl: timedelta = timedelta(hours=24), reset_ttl: timedelta = timedelta(hours=1),
                 session_idle: timedelta = timedelta(hours=8), session_absolute: timedelta = timedelta(days=14),
                 resend_interval: timedelta = timedelta(seconds=60), max_sessions: int = 10, csrf_key: bytes | None = None):
        self.dsn, self.mailer, self.app_url, self.clock = dsn, mailer, app_url.rstrip("/"), clock
        self.hasher = hasher or make_hasher()
        self.verify_ttl, self.reset_ttl, self.idle, self.absolute = verify_ttl, reset_ttl, session_idle, session_absolute
        self.resend_interval, self.max_sessions = resend_interval, max_sessions
        self._csrf_key = csrf_key or secrets.token_bytes(32)  # per process unless configured: after a restart the dashboard just fetches a fresh token
        self._dummy = self.hasher.hash(secrets.token_urlsafe(16))  # verified against when an address is unknown, so timing is the same

    # ---------------------------------------------------------------- plumbing
    @contextmanager
    def _tx(self):
        conn = connect(self.dsn)
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _event(c, user_id, kind: str, **detail) -> None:
        c.execute("INSERT INTO auth_events (user_id, kind, detail) VALUES (%s, %s, %s)", (user_id, kind, Jsonb(detail)))

    def _user(self, row) -> User:
        return User(str(row["user_id"]), row["email"], row["display_name"], row["status"])

    def _mail(self, user_id, to: str, purpose: str, subject: str, text: str) -> Delivery:
        """Send AFTER the database transaction (never inside it) and record what really happened. Never raises."""
        d = self.mailer.send(Message(to=to, subject=subject, text=text, purpose=purpose))
        try:
            with self._tx() as c:
                c.execute("INSERT INTO email_log (user_id, purpose, mode, outcome, error_class) VALUES (%s, %s, %s, %s, %s)",
                          (user_id, purpose, d.mode, d.outcome, d.error_class))
        except Exception:  # noqa: BLE001  a logging failure must not turn a delivered message into an error
            pass
        return d

    def _issue_token(self, c, user_id, purpose: str, ttl: timedelta) -> str:
        now = self.clock()
        c.execute("UPDATE auth_tokens SET used_at = %s WHERE user_id = %s AND purpose = %s AND used_at IS NULL", (now, user_id, purpose))  # one live link per purpose
        token = new_secret()
        c.execute("INSERT INTO auth_tokens (token_hash, user_id, purpose, created_at, expires_at) VALUES (%s, %s, %s, %s, %s)",
                  (_h(token), user_id, purpose, now, now + ttl))
        return token

    def _recently_mailed(self, c, user_id, purpose: str) -> bool:
        row = c.execute("SELECT max(created_at) AS t FROM auth_tokens WHERE user_id = %s AND purpose = %s", (user_id, purpose)).fetchone()
        return bool(row and row["t"] and self.clock() - row["t"] < self.resend_interval)

    def _link(self, route: str, token: str) -> str:
        return f"{self.app_url}/#/{route}?token={token}"  # a URL fragment: it is not sent to any server, proxy log or Referer

    def _verify_mail(self, user_id, email: str, token: str) -> Delivery:
        return self._mail(user_id, email, "verify_email", "Confirm your ResearchMind account",
                          "Open this link to confirm that this address is yours and activate your account:\n\n" + self._link("verify-email", token) +
                          f"\n\nThe link works once and expires in {int(self.verify_ttl.total_seconds() // 3600)} hours. If you did not create an account, ignore this message.\n")

    # ---------------------------------------------------------------- registration and mailbox verification
    def register(self, email: str, password: str, display_name: str = "") -> Delivery | None:
        """Returns what the mailer reported for the message sent (None if none was due). The caller's answer must not depend on whether the address was known."""
        email = normalize_email(email)
        if not valid_address(email):
            raise AccountError("invalid_email", 422)
        if (why := password_problem(password, email)):
            raise AccountError("weak_password", 422, why)
        name = re.sub(r"[\x00-\x1f\x7f]", "", unicodedata.normalize("NFKC", display_name or "")).strip()[:80]
        pw_hash = self.hasher.hash(unicodedata.normalize("NFKC", password))  # always computed: known and unknown addresses cost the same
        mail_after = None
        with self._tx() as c:
            row = c.execute("INSERT INTO users (email, display_name, password_hash) VALUES (%s, %s, %s) ON CONFLICT ON CONSTRAINT users_email_key_unique "
                            "DO NOTHING RETURNING user_id", (email, name, pw_hash)).fetchone()
            if row is not None:  # a new, pending account
                uid = row["user_id"]
                self._event(c, uid, "registered")
                mail_after = ("verify", uid, email, self._issue_token(c, uid, "verify_email", self.verify_ttl))
            else:
                ex = c.execute("SELECT user_id, email, status FROM users WHERE email_key = lower(%s)", (email,)).fetchone()
                if ex["status"] == "pending" and not self._recently_mailed(c, ex["user_id"], "verify_email"):
                    mail_after = ("verify", ex["user_id"], ex["email"], self._issue_token(c, ex["user_id"], "verify_email", self.verify_ttl))
                elif ex["status"] == "active" and not self._recently_mailed(c, ex["user_id"], "reset_password"):
                    mail_after = ("exists", ex["user_id"], ex["email"], None)
                self._event(c, ex["user_id"], "register_existing")
        d = None
        if mail_after:
            kind, uid, to, token = mail_after
            if kind == "verify":
                d = self._verify_mail(uid, to, token)
            else:
                d = self._mail(uid, to, "account_exists", "Someone tried to register your address",
                               "A registration was attempted with this address, but an account already exists. If this was you, sign in or use 'Forgot password'. "
                               "If it was not you, no action is needed.\n")
        return d

    def signup_counts(self) -> tuple[int, int]:
        """(accounts created in the last 24 h, accounts in total): what the hosted demo's sign-up ceilings are checked against."""
        with self._tx() as c:
            row = c.execute("SELECT count(*) FILTER (WHERE created_at > now() - interval '24 hours') AS day, count(*) AS total FROM users").fetchone()
        return int(row["day"]), int(row["total"])

    def verify_email(self, token: str) -> None:
        with self._tx() as c:
            row = c.execute("UPDATE auth_tokens SET used_at = %s WHERE token_hash = %s AND purpose = 'verify_email' AND used_at IS NULL AND expires_at > %s "
                            "RETURNING user_id", (self.clock(), _h(token or ""), self.clock())).fetchone()  # one atomic step: single use even under a race
            if row is None:
                raise AccountError("invalid_or_expired_token", 400)
            c.execute("UPDATE users SET status = 'active', email_verified_at = %s WHERE user_id = %s AND status = 'pending'", (self.clock(), row["user_id"]))
            self._event(c, row["user_id"], "email_verified")

    def resend_verification(self, email: str) -> Delivery | None:
        email = normalize_email(email)
        mail_after = None
        with self._tx() as c:
            u = c.execute("SELECT user_id, email, status FROM users WHERE email_key = lower(%s)", (email,)).fetchone()
            if u and u["status"] == "pending" and not self._recently_mailed(c, u["user_id"], "verify_email"):
                mail_after = (u["user_id"], u["email"], self._issue_token(c, u["user_id"], "verify_email", self.verify_ttl))
        return self._verify_mail(*mail_after) if mail_after else None

    # ---------------------------------------------------------------- login and sessions
    def login(self, email: str, password: str) -> LoginResult:
        email = normalize_email(email)
        pw = unicodedata.normalize("NFKC", password or "")[:MAX_PASSWORD * 4]
        with self._tx() as c:
            row = c.execute("SELECT user_id, email, display_name, status, password_hash FROM users WHERE email_key = lower(%s)", (email,)).fetchone()
        ok = False
        try:
            self.hasher.verify(row["password_hash"] if row else self._dummy, pw)
            ok = row is not None
        except (VerificationError, InvalidHashError):
            ok = False
        if not ok:
            if row:
                with self._tx() as c:
                    self._event(c, row["user_id"], "login_failed")
            raise AccountError("invalid_credentials", 401)
        if row["status"] == "pending":
            raise AccountError("email_not_verified", 403)  # only after the password was right: it reveals nothing to a stranger
        if row["status"] != "active":
            raise AccountError("invalid_credentials", 401)
        now = self.clock()
        session_token = new_secret()  # a brand-new id on every login: no session fixation
        csrf_token = self.csrf_for(session_token)
        with self._tx() as c:
            if self.hasher.check_needs_rehash(row["password_hash"]):
                c.execute("UPDATE users SET password_hash = %s WHERE user_id = %s", (self.hasher.hash(pw), row["user_id"]))
            expires = now + self.absolute
            c.execute("INSERT INTO sessions (session_hash, user_id, created_at, last_seen_at, expires_at) VALUES (%s, %s, %s, %s, %s)",
                      (_h(session_token), row["user_id"], now, now, expires))
            c.execute("UPDATE sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL AND session_hash NOT IN "
                      "(SELECT session_hash FROM sessions WHERE user_id = %s AND revoked_at IS NULL ORDER BY created_at DESC LIMIT %s)",
                      (now, row["user_id"], row["user_id"], self.max_sessions))
            self._event(c, row["user_id"], "login")
        return LoginResult(session_token, csrf_token, self._user(row), expires)

    def session(self, token: str | None) -> Session | None:
        """The live session for a cookie value, or None. Sliding idle timeout, hard absolute expiry, and a disabled user loses access at once."""
        if not token:
            return None
        now = self.clock()
        with self._tx() as c:
            row = c.execute("SELECT s.session_hash, s.expires_at, s.last_seen_at, u.user_id, u.email, u.display_name, u.status FROM sessions s "
                            "JOIN users u USING (user_id) WHERE s.session_hash = %s AND s.revoked_at IS NULL AND s.expires_at > %s AND s.last_seen_at > %s "
                            "AND u.status = 'active'", (_h(token), now, now - self.idle)).fetchone()
            if row is None:
                return None
            if now - row["last_seen_at"] > timedelta(seconds=30):
                c.execute("UPDATE sessions SET last_seen_at = %s WHERE session_hash = %s", (now, row["session_hash"]))
            return Session(row["session_hash"], self._user(row), row["expires_at"])

    def csrf_for(self, session_token: str) -> str:
        """The CSRF token for a session: HMAC(server key, session id). A page on another site can neither read the HttpOnly cookie nor compute this."""
        return hmac.new(self._csrf_key, b"csrf:" + session_token.encode(), hashlib.sha256).hexdigest()

    def csrf_ok(self, session_token: str | None, presented: str | None) -> bool:
        return bool(session_token and presented) and hmac.compare_digest(self.csrf_for(session_token), presented)

    def logout(self, session: Session) -> None:
        with self._tx() as c:
            c.execute("UPDATE sessions SET revoked_at = %s WHERE session_hash = %s AND revoked_at IS NULL", (self.clock(), session.session_hash))
            self._event(c, session.user.user_id, "logout")

    def logout_everywhere(self, user_id: str, keep: str | None = None) -> int:
        with self._tx() as c:
            n = c.execute("UPDATE sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL AND session_hash IS DISTINCT FROM %s",
                          (self.clock(), user_id, keep)).rowcount
            self._event(c, user_id, "sessions_revoked", count=n)
        return n

    # ---------------------------------------------------------------- password reset and change
    def request_reset(self, email: str) -> Delivery | None:
        email = normalize_email(email)
        mail_after = None
        with self._tx() as c:
            u = c.execute("SELECT user_id, email, status FROM users WHERE email_key = lower(%s)", (email,)).fetchone()
            if u and u["status"] == "active" and not self._recently_mailed(c, u["user_id"], "reset_password"):
                mail_after = ("reset", u["user_id"], u["email"], self._issue_token(c, u["user_id"], "reset_password", self.reset_ttl))
                self._event(c, u["user_id"], "reset_requested")
            elif u and u["status"] == "pending" and not self._recently_mailed(c, u["user_id"], "verify_email"):
                mail_after = ("verify", u["user_id"], u["email"], self._issue_token(c, u["user_id"], "verify_email", self.verify_ttl))  # not verified yet: verify first
        if not mail_after:
            return None
        kind, uid, to, token = mail_after
        if kind == "verify":
            return self._verify_mail(uid, to, token)
        return self._mail(uid, to, "reset_password", "Reset your ResearchMind password",
                          "Open this link to choose a new password:\n\n" + self._link("reset", token) +
                          f"\n\nThe link works once and expires in {int(self.reset_ttl.total_seconds() // 60)} minutes. If you did not ask for this, ignore it; your password is unchanged.\n")

    def reset_password(self, token: str, new_password: str) -> None:
        now = self.clock()
        with self._tx() as c:
            peek = c.execute("SELECT u.user_id, u.email FROM auth_tokens t JOIN users u USING (user_id) WHERE t.token_hash = %s AND t.purpose = 'reset_password' "
                             "AND t.used_at IS NULL AND t.expires_at > %s AND u.status = 'active'", (_h(token or ""), now)).fetchone()
        if peek is None:
            raise AccountError("invalid_or_expired_token", 400)
        if (why := password_problem(new_password, peek["email"])):
            raise AccountError("weak_password", 422, why)  # the token is not consumed by a rejected password
        new_hash = self.hasher.hash(unicodedata.normalize("NFKC", new_password))
        with self._tx() as c:
            row = c.execute("UPDATE auth_tokens SET used_at = %s WHERE token_hash = %s AND purpose = 'reset_password' AND used_at IS NULL AND expires_at > %s "
                            "RETURNING user_id", (now, _h(token), now)).fetchone()
            if row is None:
                raise AccountError("invalid_or_expired_token", 400)
            c.execute("UPDATE users SET password_hash = %s, password_changed_at = %s WHERE user_id = %s", (new_hash, now, row["user_id"]))
            c.execute("UPDATE sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL", (now, row["user_id"]))  # a reset signs everyone out
            self._event(c, row["user_id"], "password_reset")
        self._mail(peek["user_id"], peek["email"], "password_changed", "Your ResearchMind password was changed",
                   "The password for this account was just changed using a reset link. If this was not you, reset it again now and review your account.\n")

    def change_password(self, session: Session, current: str, new: str) -> None:
        with self._tx() as c:
            row = c.execute("SELECT password_hash, email FROM users WHERE user_id = %s", (session.user.user_id,)).fetchone()
        try:
            self.hasher.verify(row["password_hash"], unicodedata.normalize("NFKC", current or ""))
        except (VerificationError, InvalidHashError):
            raise AccountError("invalid_credentials", 401) from None
        if (why := password_problem(new, row["email"])):
            raise AccountError("weak_password", 422, why)
        new_hash, now = self.hasher.hash(unicodedata.normalize("NFKC", new)), self.clock()
        with self._tx() as c:
            c.execute("UPDATE users SET password_hash = %s, password_changed_at = %s WHERE user_id = %s", (new_hash, now, session.user.user_id))
            c.execute("UPDATE sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL AND session_hash <> %s", (now, session.user.user_id, session.session_hash))
            self._event(c, session.user.user_id, "password_changed")
        self._mail(session.user.user_id, row["email"], "password_changed", "Your ResearchMind password was changed",
                   "The password for this account was just changed. If this was not you, reset it now.\n")

    # ---------------------------------------------------------------- housekeeping
    def purge_expired(self) -> int:
        now = self.clock()
        with self._tx() as c:
            a = c.execute("DELETE FROM auth_tokens WHERE expires_at < %s OR used_at < %s", (now - timedelta(days=1), now - timedelta(days=7))).rowcount
            b = c.execute("DELETE FROM sessions WHERE expires_at < %s OR revoked_at < %s", (now - timedelta(days=1), now - timedelta(days=7))).rowcount
        return a + b
