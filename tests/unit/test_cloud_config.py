"""Hosted-deployment configuration: database URL and TLS, proxy addresses, and the public-demo start-up checks. No database, no network."""
import pytest
from backend.researchmind import settings
from backend.researchmind.cloud import build_cloud_app, check_env
from backend.researchmind.security import ApiConfig, ConfigError, client_address

GOOD = {"RM_DEPLOY_MODE": "public_demo", "DATABASE_URL": "postgresql://u:pw@db.example.test/rm", "RM_PUBLIC_APP_URL": "https://demo.example.test",
        "RM_API_ALLOWED_HOSTS": "api.example.test", "RM_MAIL_FROM": "ResearchMind <no-reply@example.test>", "RM_SMTP_HOST": "smtp.example.test",
        "RM_MAIL_MODE": "smtp", "RM_BEHIND_TLS_PROXY": "1", "RM_TRUST_PROXY_HOPS": "2", "RM_MAX_SIGNUPS_PER_DAY": "20", "RM_MAX_USERS": "200",
        "RM_API_CORS_ORIGINS": "https://demo.example.test"}


def test_a_remote_database_always_uses_tls():
    assert "sslmode=require" in settings.hosted_dsn("postgresql://u:pw@db.example.test/rm")
    assert "sslmode=verify-full" in settings.hosted_dsn("postgresql://u:pw@db.example.test/rm?sslmode=verify-full")
    for weak in ("disable", "allow", "prefer"):
        with pytest.raises(RuntimeError):
            settings.hosted_dsn(f"postgresql://u:pw@db.example.test/rm?sslmode={weak}")


def test_the_database_url_is_validated_and_the_local_port_guard_stays():
    for bad in ("mysql://u:p@h/db", "postgresql://u:p@h/", "not a url", "postgresql:///db"):
        with pytest.raises(RuntimeError):
            settings.hosted_dsn(bad)
    with pytest.raises(RuntimeError):
        settings.hosted_dsn("postgresql://u:p@127.0.0.1:5432/db")
    assert "port=5433" in settings.hosted_dsn("postgresql://u:p@127.0.0.1:5433/db")


def test_a_validation_error_never_contains_the_password():
    with pytest.raises(RuntimeError) as e:
        settings.hosted_dsn("postgresql://u:SECRETPW@db.example.test/rm?sslmode=disable")
    assert "SECRETPW" not in str(e.value)


def test_dsn_prefers_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:pw@db.example.test/rm")
    d = settings.dsn("anything")
    assert "host=db.example.test" in d and "dbname=rm" in d and "anything" not in d


def test_client_address_reads_from_the_trusted_right_end():
    assert client_address("10.0.0.1", "1.1.1.1, 2.2.2.2", 0) == "10.0.0.1"                 # no proxy trusted: the socket peer
    assert client_address("10.0.0.1", "spoof, 2.2.2.2", 1) == "2.2.2.2"
    assert client_address("10.0.0.1", "9.9.9.9, 3.3.3.3, 4.4.4.4", 2) == "3.3.3.3"
    assert client_address("10.0.0.1", "4.4.4.4", 2) == "10.0.0.1"                           # fewer entries than trusted hops: do not guess
    assert client_address("10.0.0.1", "garbage", 1) == "10.0.0.1"
    assert client_address(None, None, 1) == "unknown"


def test_limits_are_validated():
    with pytest.raises(ConfigError):
        ApiConfig(trust_proxy_hops=9)
    with pytest.raises(ConfigError):
        ApiConfig(max_users=-1)
    c = ApiConfig.from_env({"RM_TRUST_PROXY_HOPS": "2", "RM_MAX_SIGNUPS_PER_DAY": "5", "RM_MAX_PROJECTS_PER_USER": "3"})
    assert (c.trust_proxy_hops, c.max_signups_per_day, c.max_projects_per_user) == (2, 5, 3)


def test_the_cloud_entry_point_checks_pass_for_a_complete_environment():
    check_env(GOOD)


@pytest.mark.parametrize("drop", ["RM_DEPLOY_MODE", "DATABASE_URL", "RM_PUBLIC_APP_URL", "RM_API_ALLOWED_HOSTS", "RM_MAIL_FROM", "RM_SMTP_HOST", "RM_MAIL_MODE",
                                  "RM_BEHIND_TLS_PROXY", "RM_TRUST_PROXY_HOPS", "RM_MAX_SIGNUPS_PER_DAY", "RM_MAX_USERS"])
def test_every_safety_setting_is_required(drop):
    env = {k: v for k, v in GOOD.items() if k != drop}
    with pytest.raises(ConfigError):
        check_env(env)


@pytest.mark.parametrize("extra", ["RM_API_TOKEN_HASHES", "RM_API_SCHEDULER_TOKENS", "RM_API_ADMIN_USERS", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"])
def test_the_public_demo_refuses_to_hold_tokens_or_provider_keys(extra):
    with pytest.raises(ConfigError) as e:
        check_env({**GOOD, extra: "x"})
    assert "x" != str(e.value) and extra in str(e.value)


def test_local_test_mail_and_plain_http_and_wrong_mode_are_refused():
    for bad in ({"RM_MAIL_MODE": "local_test"}, {"RM_DEPLOY_MODE": "local"}, {"RM_TRUST_PROXY_HOPS": "0"}, {"RM_BEHIND_TLS_PROXY": "0"}):
        with pytest.raises(ConfigError):
            check_env({**GOOD, **bad})
    with pytest.raises(ConfigError):
        build_cloud_app({**GOOD, "RM_PUBLIC_APP_URL": "http://demo.example.test"})


def test_the_dashboard_origin_must_be_allowed_when_it_is_hosted_separately():
    with pytest.raises(ConfigError):
        build_cloud_app({k: v for k, v in GOOD.items() if k != "RM_API_CORS_ORIGINS"})


BREVO = {k: v for k, v in GOOD.items() if k != "RM_SMTP_HOST"} | {"RM_MAIL_MODE": "brevo_api", "RM_BREVO_API_KEY": "xkeysib-test"}


def test_the_https_mail_mode_is_accepted_and_needs_its_key_not_an_smtp_host():
    check_env(BREVO)
    with pytest.raises(ConfigError) as e:
        check_env({k: v for k, v in BREVO.items() if k != "RM_BREVO_API_KEY"})
    assert "RM_BREVO_API_KEY" in str(e.value)
    with pytest.raises(ConfigError):
        check_env({k: v for k, v in GOOD.items() if k != "RM_SMTP_HOST"})  # smtp mode still needs its host
    with pytest.raises(ConfigError):
        check_env({**BREVO, "RM_MAIL_MODE": "local_test"})                 # never simulated in the hosted demo
