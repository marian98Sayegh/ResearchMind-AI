"""Hosted public-demo configuration. Pure validation plus app construction, so it can be tested without a server, a socket or a real database.

The public demo is deliberately narrow: accounts with verified e-mail, a synthetic read-only demo project anyone may open, and NO research execution
(the Controller is built with research_enabled=False and the API refuses the run/routing/key routes on top of that). Nothing here can start Ollama,
contact a model provider, or run a schedule. Secrets come only from the environment and are never printed."""
from __future__ import annotations
import os
from pathlib import Path
from typing import Mapping
from . import mailer as mail
from . import settings
from .accounts import Accounts, make_hasher
from .api import create_app
from .controller import Controller, Principal
from .demo import DEMO_USER
from .security import ApiConfig, ConfigError, parse_hosts, parse_origins

REQUIRED = ("DATABASE_URL", "RM_PUBLIC_APP_URL", "RM_API_ALLOWED_HOSTS", "RM_MAIL_FROM")
FORBIDDEN = ("RM_API_TOKEN_HASHES", "RM_API_SCHEDULER_TOKENS", "RM_API_ADMIN_USERS", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")


def check_env(env: Mapping[str, str]) -> None:
    """Refuse to start a hosted server that is missing a safety setting or carries something the public demo must never hold."""
    if (env.get("RM_DEPLOY_MODE") or "").strip() != "public_demo":
        raise ConfigError("RM_DEPLOY_MODE must be public_demo (this entry point serves only the public demo)")
    mail_mode = (env.get("RM_MAIL_MODE") or "").strip().lower()
    need = REQUIRED + (("RM_SMTP_HOST",) if mail_mode == "smtp" else ("RM_BREVO_API_KEY",) if mail_mode == "brevo_api" else ())
    missing = [k for k in need if not (env.get(k) or "").strip()]
    if missing:
        raise ConfigError("missing settings: " + ", ".join(missing))
    held = [k for k in FORBIDDEN if (env.get(k) or "").strip()]
    if held:
        raise ConfigError("the public demo must not hold: " + ", ".join(held))
    if mail_mode not in ("smtp", "brevo_api"):
        raise ConfigError("RM_MAIL_MODE must be smtp or brevo_api: verification e-mail is required and is never simulated in the hosted demo")
    if (env.get("RM_BEHIND_TLS_PROXY") or "").strip() != "1":
        raise ConfigError("set RM_BEHIND_TLS_PROXY=1 to confirm TLS is terminated by the host's proxy (this server speaks plain HTTP behind it)")
    if int(env.get("RM_TRUST_PROXY_HOPS") or 0) < 1:
        raise ConfigError("RM_TRUST_PROXY_HOPS must be at least 1, or every visitor would share one rate-limit address")
    if not (env.get("RM_MAX_SIGNUPS_PER_DAY") or "").strip() or not (env.get("RM_MAX_USERS") or "").strip():
        raise ConfigError("set RM_MAX_SIGNUPS_PER_DAY and RM_MAX_USERS: open registration needs hard ceilings")


def demo_exists(ctl: Controller) -> bool:
    return bool(ctl.list_projects(Principal(DEMO_USER)))


def build_cloud_app(env: Mapping[str, str] = os.environ, *, ctl: Controller | None = None, accounts: Accounts | None = None):
    check_env(env)
    try:
        base = mail.app_base_url(env)
    except mail.MailConfigError as e:
        raise ConfigError(str(e)) from None
    if not base.startswith("https://"):
        raise ConfigError("RM_PUBLIC_APP_URL must be https")
    config = ApiConfig.from_env({**env, "RM_COOKIE_SECURE": "1"}, hsts=True)
    same_host = base.split("//", 1)[1].split(":")[0].lower() in parse_hosts(env.get("RM_API_ALLOWED_HOSTS"))
    if base not in parse_origins(env.get("RM_API_CORS_ORIGINS")) and not same_host:
        # A dashboard on another host (the Vercel rewrite) reaches the API with ITS origin in the Origin header; without this entry every sign-in is refused.
        raise ConfigError("RM_API_CORS_ORIGINS must include RM_PUBLIC_APP_URL when the dashboard's address differs from the API's")
    dsn = settings.dsn()
    ctl = ctl or Controller(dsn, research_enabled=False)
    if accounts is None:
        try:
            accounts = Accounts(dsn, mail.from_env(env), app_url=base, hasher=make_hasher(env))
        except (mail.MailConfigError, ValueError) as e:
            raise ConfigError(f"invalid mail configuration: {e}") from None
    static = (env.get("RM_SERVE_FRONTEND_DIR") or "").strip() or None
    return create_app(ctl, token_hashes={}, scheduler_tokens={}, admin_users=set(), config=config, mode="public_demo", accounts=accounts,
                      demo_owner=DEMO_USER if demo_exists(ctl) else None, static_dir=str(Path(static)) if static else None)
