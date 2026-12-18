import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    redis_url: str
    github_app_id: str
    github_app_private_key: str
    github_webhook_secret: str
    github_client_id: str
    github_client_secret: str
    session_secret: str
    public_base_url: str
    internal_metrics_token: str | None
    audit_signing_private_key: str
    paddle_webhook_secret: str
    paddle_client_token: str
    paddle_environment: str
    paddle_api_key: str | None
    github_app_slug: str
    resend_api_key: str | None
    email_from_address: str
    email_reply_to_address: str
    affiliate_admin_token: str | None
    pushover_api_token: str | None
    sentry_dsn: str | None
    sentry_environment: str


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


# HKDF (auth._derive_key) runs with salt=None, so SESSION_SECRET's own
# entropy is the only thing standing between an attacker and both derived
# subkeys: cookie-signing (forge any session) and the Fernet key that
# decrypts every stored GitHub OAuth token. _required_env only ever checked
# "non-empty" - a deploy could set this to a short, guessable value and
# start up without any warning. 32 raw characters is a floor, not a
# guarantee of real entropy, but it rules out the trivially weak case
# (a password, a short word) this same class of check exists to catch.
_SESSION_SECRET_MIN_LENGTH = 32


def _required_session_secret() -> str:
    value = _required_env("SESSION_SECRET")
    if len(value) < _SESSION_SECRET_MIN_LENGTH:
        raise RuntimeError(
            f"SESSION_SECRET must be at least {_SESSION_SECRET_MIN_LENGTH} characters "
            "(it's the root key for session-cookie signing and stored OAuth-token "
            "encryption - generate one with, e.g., `openssl rand -hex 32`)"
        )
    return value


def _load_private_key() -> str:
    # A PEM private key contains real newlines, which plain env-file values
    # (docker run/compose --env-file) reject outright - confirmed empirically
    # against the actual GitHub App key, not assumed. GITHUB_APP_PRIVATE_KEY_PATH
    # (a mounted file) is the primary path; GITHUB_APP_PRIVATE_KEY stays as a
    # fallback for environments that inject the value some other way (e.g. a
    # secrets manager that sets real env vars directly, bypassing env-file
    # parsing entirely).
    path = os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH", "")
    if path:
        value = Path(path).read_text(encoding="utf-8").strip()
        if not value:
            raise RuntimeError("GITHUB_APP_PRIVATE_KEY_PATH points to an empty file")
        return value
    return _required_env("GITHUB_APP_PRIVATE_KEY")


def _paddle_environment() -> str:
    # Flash review (PR #32) correctly flagged hardcoded sandbox Paddle
    # credentials in frontend.py: a deploy that silently forgot to swap them
    # would take real payments in sandbox mode forever, or reject them
    # outright. Failing loudly here beats a live checkout that quietly never
    # charges anyone.
    value = os.environ.get("PADDLE_ENVIRONMENT", "sandbox").strip() or "sandbox"
    if value not in ("sandbox", "production"):
        raise RuntimeError(f"PADDLE_ENVIRONMENT must be 'sandbox' or 'production', got {value!r}")
    return value


def _paddle_client_token(environment: str) -> str:
    token = _required_env("PADDLE_CLIENT_TOKEN")
    if environment == "production" and token.startswith("test_"):
        raise RuntimeError(
            "PADDLE_ENVIRONMENT is 'production' but PADDLE_CLIENT_TOKEN looks like a sandbox "
            "token (starts with 'test_') - refusing to start with a config that would silently "
            "process live checkouts against the sandbox"
        )
    return token


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # Called at the top of nearly every route and job (56 call sites) -
    # without caching, every single one re-reads the mounted private-key
    # file from disk and re-parses/re-validates every env var from scratch,
    # every time. Safe to cache for a process's whole lifetime: env vars and
    # mounted secret files are fixed at container start and don't change
    # until the next deploy restarts the process anyway. Tests that rely on
    # get_settings() reflecting their own monkeypatched env vars need
    # get_settings.cache_clear() between tests - see conftest.py's autouse
    # fixture for that.
    paddle_environment = _paddle_environment()
    return Settings(
        database_url=_required_env("DATABASE_URL"),
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        github_app_id=_required_env("GITHUB_APP_ID"),
        github_app_private_key=_load_private_key(),
        github_webhook_secret=_required_env("GITHUB_WEBHOOK_SECRET"),
        github_client_id=_required_env("GITHUB_CLIENT_ID"),
        github_client_secret=_required_env("GITHUB_CLIENT_SECRET"),
        session_secret=_required_session_secret(),
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "https://aletheore.com"),
        internal_metrics_token=os.environ.get("INTERNAL_METRICS_TOKEN", "").strip() or None,
        audit_signing_private_key=_required_env("AUDIT_SIGNING_PRIVATE_KEY"),
        paddle_webhook_secret=_required_env("PADDLE_WEBHOOK_SECRET"),
        paddle_client_token=_paddle_client_token(paddle_environment),
        paddle_environment=paddle_environment,
        # Optional, not required: the server ran fine before any code ever
        # needed to call OUT to Paddle (webhooks only ever came in). Seat
        # billing is the first feature that needs this - degrade that one
        # feature gracefully rather than refusing to start over a key
        # nothing else depends on.
        paddle_api_key=os.environ.get("PADDLE_API_KEY", "").strip() or None,
        github_app_slug=_required_env("GITHUB_APP_SLUG"),
        # Optional, not required: transactional email is additive - a
        # missing key means send_transactional_email_job logs and skips
        # rather than the server refusing to start, since nothing else
        # depends on outbound mail actually working.
        resend_api_key=os.environ.get("RESEND_API_KEY", "").strip() or None,
        # notify.aletheore.com is a dedicated sending-only subdomain (no
        # receiving capability) so transactional volume never touches
        # aletheore.com's own reputation or the Hostinger-hosted MX that
        # support@aletheore.com actually receives on. Replies still need
        # somewhere real to land, hence email_reply_to_address below.
        email_from_address=os.environ.get(
            "EMAIL_FROM_ADDRESS", "Aletheore <hello@notify.aletheore.com>"
        ),
        email_reply_to_address=os.environ.get("EMAIL_REPLY_TO_ADDRESS", "support@aletheore.com"),
        # Gates the internal affiliate-program admin routes (create
        # affiliate, view report, mark paid) - same optional/404-if-unset
        # pattern as internal_metrics_token, and deliberately a separate
        # secret from it: this token can create real Paddle discount codes
        # and see revenue, a different privilege level than read-only queue
        # stats.
        affiliate_admin_token=os.environ.get("AFFILIATE_ADMIN_TOKEN", "").strip() or None,
        # Optional, not required: the endpoint-monitoring Pushover channel is
        # additive, same as resend_api_key above - an installation can still
        # have a pushover_user_key saved from before this was configured (or
        # after it's removed), and _send_alerts_if_configured just skips
        # that channel rather than the server refusing to start.
        pushover_api_token=os.environ.get("PUSHOVER_API_TOKEN", "").strip() or None,
        # Optional, not required: empty means init_sentry() (sentry_config.py)
        # no-ops - local dev, tests, and CI need zero Sentry configuration.
        sentry_dsn=os.environ.get("SENTRY_DSN", "").strip() or None,
        # Only meaningfully read when sentry_dsn is also set.
        sentry_environment=os.environ.get("SENTRY_ENVIRONMENT", "production").strip()
        or "production",
    )
