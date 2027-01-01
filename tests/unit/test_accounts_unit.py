"""Stage 18, no database: password hashing and policy, the e-mail adapters (local test mode must never pretend to send), SMTP configuration rules."""
import json
import pytest
from argon2 import PasswordHasher, Type
from backend.researchmind import mailer as mail
from backend.researchmind.accounts import AccountError, make_hasher, normalize_email, password_problem
from backend.researchmind.security import ApiConfig

FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, type=Type.ID)


# ---------------------------------------------------------------- hashing
def test_passwords_are_hashed_with_argon2id_and_a_fresh_salt_every_time():
    a, b = FAST.hash("correct horse battery"), FAST.hash("correct horse battery")
    assert a.startswith("$argon2id$") and b.startswith("$argon2id$") and a != b  # the salt is random per hash
    assert "correct horse" not in a and FAST.verify(a, "correct horse battery")
    with pytest.raises(Exception):
        FAST.verify(a, "wrong")


def test_production_argon2_parameters_cannot_be_set_below_the_owasp_floor():
    h = make_hasher({})
    assert (h._parameters.time_cost, h._parameters.memory_cost, h._parameters.type) == (3, 65536, Type.ID)
    for env in ({"RM_ARGON2_MEMORY_KIB": "1024"}, {"RM_ARGON2_TIME": "1"}):
        with pytest.raises(ValueError):
            make_hasher(env)


# ---------------------------------------------------------------- policy
@pytest.mark.parametrize("pw,email,why", [
    ("short1", "a@b.example.test", "too_short"), ("x" * 129, "a@b.example.test", "too_long"), ("aaaaaaaaaaaaaaaa", "a@b.example.test", "too_common"),
    ("password1234", "a@b.example.test", "too_common"), ("ResearchMind1", "a@b.example.test", "too_common"), ("alice.smith@example.test", "alice.smith@example.test", "too_common"),
    ("alice.smith-2026", "alice.smith@example.test", "too_common"),
])
def test_weak_passwords_are_refused_with_a_reason_code(pw, email, why):
    assert password_problem(pw, email) == why


def test_a_long_unremarkable_passphrase_is_accepted_and_there_are_no_composition_rules():
    assert password_problem("purple-otter-sings-quietly", "alice@example.test") is None
    assert password_problem("an entirely lowercase passphrase", "") is None


def test_email_normalisation_is_unicode_compatible_and_trimmed():
    assert normalize_email("  Ａlice@Example.test ") == "Alice@Example.test"
    assert not mail.valid_address("a@b") and not mail.valid_address("a b@c.example.test") and not mail.valid_address("a@b.example.test\nBcc: x@y.example.test")
    assert mail.valid_address("first.last+tag@sub.example.test")


def test_account_errors_carry_only_a_code_never_input():
    e = AccountError("weak_password", 422, "too_short")
    assert str(e) == "weak_password" and e.status == 422


# ---------------------------------------------------------------- e-mail adapters
def test_local_test_mode_writes_a_file_and_reports_simulated_never_sent(tmp_path):
    m = mail.LocalTestMailer(tmp_path / "box")
    d = m.send(mail.Message("a@b.example.test", "Subject", "link: https://x", "verify_email"))
    assert (d.mode, d.outcome, d.really_sent) == ("local_test", "simulated", False)
    (f,) = list((tmp_path / "box").glob("*.json"))
    saved = json.loads(f.read_text(encoding="utf-8"))
    assert saved["to"] == "a@b.example.test" and "SIMULATED" in saved["note"] and "nothing was sent" in saved["note"]


def test_a_mailer_that_cannot_write_reports_failed_not_simulated(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert mail.LocalTestMailer(blocker / "sub").send(mail.Message("a@b.example.test", "s", "t", "verify_email")).outcome == "failed"


class FakeSmtp:
    log = []

    def __init__(self, refuse=None, fail=None):
        self.refuse, self.fail = refuse or {}, fail

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, u, p):
        FakeSmtp.log.append(("login", u))

    def send_message(self, m):
        if self.fail:
            raise self.fail
        FakeSmtp.log.append(("send", m["To"], m["Subject"]))
        return self.refuse


def smtp(**kw):
    cfg = mail.SmtpSettings(host="smtp.example.net", port=587, sender="ResearchMind <no-reply@example.test>", username="u", password="p")
    return mail.SmtpMailer(cfg, connect=lambda c: FakeSmtp(**kw))


def test_smtp_reports_sent_only_when_the_server_accepted_the_message():
    FakeSmtp.log.clear()
    d = smtp().send(mail.Message("a@b.example.test", "Hi", "t", "verify_email"))
    assert (d.mode, d.outcome, d.really_sent) == ("smtp", "sent", True) and ("send", "a@b.example.test", "Hi") in FakeSmtp.log


def test_smtp_failure_and_refused_recipient_are_failed_with_an_error_class_not_the_server_text():
    d = smtp(fail=OSError("535 bad credentials for secret-user")).send(mail.Message("a@b.example.test", "Hi", "t", "verify_email"))
    assert (d.outcome, d.error_class) == ("failed", "OSError") and "secret" not in repr(d)
    assert smtp(refuse={"a@b.example.test": (550, b"no")}).send(mail.Message("a@b.example.test", "Hi", "t", "verify_email")).outcome == "failed"


def test_smtp_configuration_rules():
    ok = dict(host="smtp.example.net", port=587, sender="no-reply@example.test")
    with pytest.raises(mail.MailConfigError):
        mail.SmtpSettings(**{**ok, "security": "none"})                      # plaintext to a remote host
    with pytest.raises(mail.MailConfigError):
        mail.SmtpSettings(host="127.0.0.1", port=25, sender="a@b.example.test", security="none", username="u", password="p")  # never a password in the clear
    with pytest.raises(mail.MailConfigError):
        mail.SmtpSettings(**ok, username="u")                                # half a credential
    with pytest.raises(mail.MailConfigError):
        mail.SmtpSettings(**{**ok, "sender": "not-an-address"})
    mail.SmtpSettings(host="127.0.0.1", port=1025, sender="a@b.example.test", security="none")  # a local relay is fine


def test_mail_mode_defaults_to_local_test_and_smtp_is_opt_in(tmp_path):
    assert mail.from_env({"RM_MAILBOX_DIR": str(tmp_path)}).mode == "local_test"
    with pytest.raises(mail.MailConfigError):
        mail.from_env({"RM_MAIL_MODE": "smtp"})  # no silent fallback to anything when real delivery is half configured
    with pytest.raises(mail.MailConfigError):
        mail.from_env({"RM_MAIL_MODE": "carrier-pigeon"})
    assert mail.from_env({"RM_MAIL_MODE": "smtp", "RM_SMTP_HOST": "smtp.example.net", "RM_MAIL_FROM": "a@example.test"}).mode == "smtp"


def test_link_base_url_must_be_https_except_for_localhost():
    assert mail.app_base_url({}) == "http://localhost:5173"
    assert mail.app_base_url({"RM_PUBLIC_APP_URL": "https://app.example.org/"}) == "https://app.example.org"
    with pytest.raises(mail.MailConfigError):
        mail.app_base_url({"RM_PUBLIC_APP_URL": "http://app.example.org"})


def test_secure_cookie_config_is_read_from_the_environment():
    assert ApiConfig.from_env({"RM_COOKIE_SECURE": "1"}).secure_cookies and not ApiConfig.from_env({}).secure_cookies
    assert ApiConfig.from_env({}, hsts=True).secure_cookies  # TLS terminating here implies secure cookies


# ---- Brevo HTTPS API mailer -------------------------------------------------------------------------------------------------------------------------------
import io
import json as _json
import urllib.error as _ue

KEY = "xkeysib-SECRET-KEY-VALUE"


class _Resp:
    def __init__(self, status): self.status = status
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def getcode(self): return self.status


def _brevo(opener):
    return mail.BrevoApiMailer(mail.BrevoSettings(api_key=KEY, sender="ResearchMind <no-reply@example.test>"), opener=opener)


MSG = mail.Message("a@b.example.test", "Verify", "link: https://demo.example.test/#/verify?t=ONETIME", "verify_email")


def test_brevo_sends_one_https_post_to_the_fixed_endpoint_with_the_key_only_in_the_header():
    seen = {}

    def opener(req, timeout):
        seen.update(url=req.full_url, method=req.get_method(), headers={k.lower(): v for k, v in req.header_items()}, body=_json.loads(req.data), timeout=timeout)
        return _Resp(201)
    d = _brevo(opener).send(MSG)
    assert (d.mode, d.outcome, d.really_sent) == ("brevo_api", "sent", True)
    assert seen["url"] == "https://api.brevo.com/v3/smtp/email" and seen["method"] == "POST" and seen["timeout"] <= 15
    assert seen["headers"]["api-key"] == KEY and KEY not in _json.dumps(seen["body"])
    assert seen["body"]["sender"] == {"email": "no-reply@example.test", "name": "ResearchMind"} and seen["body"]["to"] == [{"email": "a@b.example.test"}]
    assert seen["body"]["subject"] == "Verify" and "ONETIME" in seen["body"]["textContent"]


@pytest.mark.parametrize("failure", [_ue.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b"a@b.example.test " + KEY.encode())), TimeoutError("x " + KEY),
                                     _ue.URLError("dns"), ConnectionResetError()])
def test_brevo_failures_are_reported_as_failed_and_leak_nothing(failure, caplog):
    def opener(req, timeout): raise failure
    with caplog.at_level("DEBUG"):
        d = _brevo(opener).send(MSG)
    assert d.outcome == "failed" and not d.really_sent and KEY not in (d.error_class or "") and "example.test" not in (d.error_class or "")
    assert KEY not in caplog.text and "ONETIME" not in caplog.text and "a@b.example.test" not in caplog.text


def test_brevo_a_non_2xx_answer_is_never_reported_as_sent():
    assert _brevo(lambda req, timeout: _Resp(202 + 200)).send(MSG).outcome == "failed"


def test_brevo_configuration_is_validated_and_the_key_never_appears_in_a_repr():
    with pytest.raises(mail.MailConfigError):
        mail.from_env({"RM_MAIL_MODE": "brevo_api", "RM_MAIL_FROM": "a@example.test"})          # no key
    with pytest.raises(mail.MailConfigError):
        mail.from_env({"RM_MAIL_MODE": "brevo_api", "RM_BREVO_API_KEY": "k", "RM_MAIL_FROM": "not-an-address"})
    with pytest.raises(mail.MailConfigError):
        mail.BrevoSettings(api_key="k\r\nBcc: x", sender="a@example.test")
    m = mail.from_env({"RM_MAIL_MODE": "brevo_api", "RM_BREVO_API_KEY": KEY, "RM_MAIL_FROM": "a@example.test"})
    assert m.mode == "brevo_api" and KEY not in repr(m) and KEY not in repr(m.cfg)
