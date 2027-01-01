"""Stage 18 e-mail delivery. One small interface, four implementations, and one rule: the result says what REALLY happened.

  LocalTestMailer  writes the message to a git-ignored folder (.mailbox/) and returns outcome 'simulated'. No message leaves this machine, and
                   nothing in the API or the dashboard may describe it as sent.
  SmtpMailer       real delivery through a configured SMTP server (STARTTLS or implicit TLS; credentials from the environment only).
                   'sent' means the server accepted the message for delivery, never that the person read it.
  BrevoApiMailer   real delivery through Brevo's HTTPS transactional API (port 443). Hosts that block outbound SMTP (Render's free web services
                   block ports 25, 465 and 587) can still use it. 'sent' means Brevo accepted the message (HTTP 201), never that it was read.
  MemoryMailer     for tests: keeps messages in a list, outcome 'simulated'.

Delivery never raises into the account flow: a failure is returned as outcome 'failed' with an error class (never the server's text, which can echo
credentials or addresses). Message bodies carry one-time links; they are never logged and never stored in the database."""
from __future__ import annotations
import json
import logging
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from pathlib import Path
from typing import Mapping, Protocol
from . import settings

log = logging.getLogger("researchmind.mail")
LOOPBACK = ("127.0.0.1", "localhost", "::1")
_EMAIL = re.compile(r"^[^@\s<>\"',;:()\[\]\\]{1,64}@[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.[A-Za-z]{2,63}$")


class MailConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    text: str
    purpose: str  # verify_email | reset_password | account_exists | password_changed


@dataclass(frozen=True)
class Delivery:
    mode: str      # 'local_test' | 'smtp' | 'brevo_api'
    outcome: str   # 'simulated' | 'sent' | 'failed'
    error_class: str | None = None

    @property
    def really_sent(self) -> bool:
        return self.outcome == "sent"


class Mailer(Protocol):
    mode: str

    def send(self, msg: Message) -> Delivery: ...


def valid_address(addr: str) -> bool:
    """A conservative syntax check (no display names, no header-injection characters). The mailbox itself is proven only by the verification link."""
    return len(addr) <= 254 and bool(_EMAIL.fullmatch(addr)) and "\r" not in addr and "\n" not in addr


@dataclass
class MemoryMailer:
    mode: str = "local_test"
    sent: list[Message] = field(default_factory=list)

    def send(self, msg: Message) -> Delivery:
        self.sent.append(msg)
        return Delivery(self.mode, "simulated")

    def last(self, to: str | None = None, purpose: str | None = None) -> Message | None:
        return next((m for m in reversed(self.sent) if (to is None or m.to.lower() == to.lower()) and (purpose is None or m.purpose == purpose)), None)


class LocalTestMailer:
    """Development mode. The folder is created owner-only where the platform allows and is git-ignored. Read it with scripts/dev_mailbox.py."""
    mode = "local_test"

    def __init__(self, directory: Path | str | None = None):
        self.dir = Path(directory or settings.ROOT / ".mailbox")

    def send(self, msg: Message) -> Delivery:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            name = f"{uuid.uuid4().hex}.json"
            tmp = self.dir / (name + ".tmp")
            tmp.write_text(json.dumps({"to": msg.to, "subject": msg.subject, "text": msg.text, "purpose": msg.purpose,
                                       "note": "SIMULATED: written to this folder only; nothing was sent over the network."}), encoding="utf-8")
            os.replace(tmp, self.dir / name)
            return Delivery(self.mode, "simulated")
        except OSError as e:
            return Delivery(self.mode, "failed", type(e).__name__)


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    sender: str
    security: str = "starttls"  # starttls | ssl | none (none only for a loopback relay)
    username: str | None = None
    password: str | None = None
    timeout: float = 15.0

    def __post_init__(self):
        if not self.host or not (1 <= self.port <= 65535) or not valid_address(parseaddr(self.sender)[1]):
            raise MailConfigError("SMTP needs RM_SMTP_HOST, a valid RM_SMTP_PORT and RM_MAIL_FROM")
        if self.security not in ("starttls", "ssl", "none"):
            raise MailConfigError("RM_SMTP_SECURITY must be starttls, ssl or none")
        if self.security == "none" and (self.host not in LOOPBACK or self.username):
            raise MailConfigError("unencrypted SMTP is only allowed to a loopback relay and never with a password")
        if bool(self.username) != bool(self.password):
            raise MailConfigError("set both RM_SMTP_USERNAME and RM_SMTP_PASSWORD, or neither")


class SmtpMailer:
    mode = "smtp"

    def __init__(self, cfg: SmtpSettings, *, connect=None):
        self.cfg, self._connect = cfg, connect  # `connect` is a test seam: a callable returning an smtplib-like object

    def _open(self):
        c = self.cfg
        if self._connect:
            return self._connect(c)
        ctx = ssl.create_default_context()  # certificate and host name are always verified
        if c.security == "ssl":
            return smtplib.SMTP_SSL(c.host, c.port, timeout=c.timeout, context=ctx)
        s = smtplib.SMTP(c.host, c.port, timeout=c.timeout)
        if c.security == "starttls":
            s.starttls(context=ctx)
        return s

    def send(self, msg: Message) -> Delivery:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.cfg.sender, msg.to, msg.subject
        m.set_content(msg.text)
        try:
            with self._open() as s:
                if self.cfg.username:
                    s.login(self.cfg.username, self.cfg.password)
                refused = s.send_message(m)
            if refused:  # the server refused the recipient: not delivered
                return Delivery(self.mode, "failed", "RecipientRefused")
            return Delivery(self.mode, "sent")
        except Exception as e:  # noqa: BLE001  never log the text: SMTP errors can echo credentials and addresses
            log.error("smtp delivery failed: %s", type(e).__name__)
            return Delivery(self.mode, "failed", type(e).__name__)

BREVO_URL = "https://api.brevo.com/v3/smtp/email"  # fixed: the key is only ever sent to this address, never to a configurable host


@dataclass(frozen=True)
class BrevoSettings:
    api_key: str = field(repr=False)  # never shown in a repr, a log line or an error
    sender: str
    timeout: float = 10.0

    def __post_init__(self):
        name, addr = parseaddr(self.sender)
        if not self.api_key or not valid_address(addr):
            raise MailConfigError("Brevo API mail needs RM_BREVO_API_KEY and a valid RM_MAIL_FROM")
        if any(ch in self.api_key for ch in "\r\n \t") or any(ch in name for ch in "\r\n"):
            raise MailConfigError("RM_BREVO_API_KEY or RM_MAIL_FROM contains forbidden characters")


class BrevoApiMailer:
    mode = "brevo_api"

    def __init__(self, cfg: BrevoSettings, *, opener=None):
        self.cfg, self._open = cfg, opener or urllib.request.urlopen  # `opener` is a test seam; production always uses urlopen on BREVO_URL

    def send(self, msg: Message) -> Delivery:
        name, addr = parseaddr(self.cfg.sender)
        payload = {"sender": {"email": addr, **({"name": name} if name else {})}, "to": [{"email": msg.to}], "subject": msg.subject, "textContent": msg.text}
        req = urllib.request.Request(BREVO_URL, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"api-key": self.cfg.api_key, "content-type": "application/json", "accept": "application/json"})
        try:
            with self._open(req, timeout=self.cfg.timeout) as r:
                status = getattr(r, "status", None) or r.getcode()
            if status in (200, 201):
                return Delivery(self.mode, "sent")
            log.error("brevo delivery failed: http %s", status)
            return Delivery(self.mode, "failed", f"Http{status}")
        except urllib.error.HTTPError as e:  # never log the body: it can echo the address; the status alone is enough to diagnose (401 = wrong key, 400 = sender not verified)
            log.error("brevo delivery failed: http %s", e.code)
            return Delivery(self.mode, "failed", f"Http{e.code}")
        except Exception as e:  # noqa: BLE001  the class name only: error text can include the request or the address
            log.error("brevo delivery failed: %s", type(e).__name__)
            return Delivery(self.mode, "failed", type(e).__name__)


def from_env(env: Mapping[str, str] = os.environ) -> Mailer:
    """RM_MAIL_MODE=local_test (default), smtp or brevo_api. Real delivery is opt-in and needs its full configuration; there is no silent fallback to anything."""
    mode = (env.get("RM_MAIL_MODE") or "local_test").strip().lower()
    if mode == "local_test":
        return LocalTestMailer(env.get("RM_MAILBOX_DIR"))
    if mode == "smtp":
        return SmtpMailer(SmtpSettings(host=env.get("RM_SMTP_HOST", "").strip(), port=int(env.get("RM_SMTP_PORT") or 587),
                                       sender=env.get("RM_MAIL_FROM", "").strip(), security=(env.get("RM_SMTP_SECURITY") or "starttls").strip().lower(),
                                       username=env.get("RM_SMTP_USERNAME") or None, password=env.get("RM_SMTP_PASSWORD") or None))
    if mode == "brevo_api":
        return BrevoApiMailer(BrevoSettings(api_key=(env.get("RM_BREVO_API_KEY") or "").strip(), sender=env.get("RM_MAIL_FROM", "").strip()))
    raise MailConfigError("RM_MAIL_MODE must be local_test, smtp or brevo_api")


def app_base_url(env: Mapping[str, str] = os.environ) -> str:
    """Where the dashboard lives; one-time links point here. https is required unless the host is loopback."""
    url = (env.get("RM_PUBLIC_APP_URL") or "http://localhost:5173").rstrip("/")
    m = re.fullmatch(r"(https?)://([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(:\d{1,5})?", url)
    if not m or (m.group(1) == "http" and m.group(2) not in ("localhost", "127.0.0.1", "[::1]")):
        raise MailConfigError("RM_PUBLIC_APP_URL must be https (plain http only for localhost)")
    return url
