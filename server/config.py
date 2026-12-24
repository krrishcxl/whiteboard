import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

# Walk up from this file to find a .env (works from any cwd). Tests set WB_SKIP_DOTENV to stay clear of it
if not os.getenv("WB_SKIP_DOTENV"):
    load_dotenv(Path(__file__).parent.parent / ".env")


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


# For production: only serve https, and mark the session cookie as https-only
REQUIRE_HTTPS: bool = _flag("REQUIRE_HTTPS")
# Lets anyone who can reach the server create an account
ALLOW_SIGNUP: bool = _flag("ALLOW_SIGNUP")

# Verified addresses at these domains may create an account even when sign-up is closed
ALLOWED_EMAIL_DOMAINS: set[str] = {d.strip().lower() for d in os.getenv("ALLOWED_EMAIL_DOMAINS", "").split(",") if d.strip()}

GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
# Any other OpenID Connect provider
OIDC_NAME: str = os.getenv("OIDC_NAME", "").strip() or "single sign-on"
OIDC_ISSUER: str = os.getenv("OIDC_ISSUER", "").strip()
OIDC_CLIENT_ID: str = os.getenv("OIDC_CLIENT_ID", "").strip()
OIDC_CLIENT_SECRET: str = os.getenv("OIDC_CLIENT_SECRET", "").strip()

SECRET_KEY: str = os.getenv("SECRET_KEY", "")
if SECRET_KEY in ("", "change-me-to-a-random-secret", "dev-secret-change-in-production"):
    # These values are public, so anyone could sign their own tokens with them
    if REQUIRE_HTTPS:
        raise SystemExit(
            "Set SECRET_KEY to a random value before running in production. Generate one with:\n"
            '  python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    SECRET_KEY = secrets.token_urlsafe(48)
    print("WARNING: SECRET_KEY is not set in .env. Using a temporary one until the next restart.")
ALGORITHM: str = "HS256"

DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
if not DATABASE_URL.startswith(("postgresql://", "postgres://")):
    raise SystemExit(
        "Set DATABASE_URL to a PostgreSQL database, for example:\n"
        "  DATABASE_URL=postgresql://drawl:PASSWORD@localhost:5432/drawl"
    )
try:
    conninfo_to_dict(DATABASE_URL)
except ProgrammingError:  # its message can show part of the password
    raise SystemExit(
        "DATABASE_URL is not a valid address. Special characters in the password must be"
        " percent-encoded, for example %40 for @."
    ) from None
# Where settings.json and backups are kept
DATA_DIR: str = os.getenv("DATA_DIR") or "data"
BACKUP_DIR: str = os.getenv("BACKUP_DIR") or str(Path(DATA_DIR) / "backups")
BACKUP_KEEP: int = int(os.getenv("BACKUP_KEEP") or 14)  # daily copies to keep; 0 turns them off
# Turns on the chat panel and the endpoint behind it, which spends AI credit
AI_ENABLED: bool = _flag("AI_ENABLED")
AI_MODEL: str = os.getenv("WB_MODEL", "gpt-4o")
# The most the whole site may spend on AI in a calendar month, in US dollars; 0 for no limit.
# Reaching it pauses the chat for everyone but site admins until the next month
AI_MONTHLY_BUDGET: float = float(os.getenv("AI_MONTHLY_BUDGET") or 50)
# The model's prices in US dollars per million tokens, to work out what was spent. Defaults are gpt-4o's
AI_PRICE_IN: float = float(os.getenv("AI_PRICE_IN") or 2.5)
AI_PRICE_OUT: float = float(os.getenv("AI_PRICE_OUT") or 10)
# Keys set from the web page are tried with the provider before they are saved; false skips that
AI_KEY_CHECK: bool = os.getenv("AI_KEY_CHECK", "true").strip().lower() not in ("0", "false", "no", "off")
MAX_EVENTS_PER_BATCH: int = 500

# Paid plans through Stripe. Without STRIPE_WEBHOOK_SECRET nobody can upgrade, and everyone is on Free
STRIPE_WEBHOOK_SECRET: str = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()  # whsec_..., checks notifications came from Stripe
STRIPE_SECRET_KEY: str = os.getenv("STRIPE_SECRET_KEY", "").strip()  # reads subscriptions; a restricted key with Subscriptions: read
STRIPE_PRO_PRODUCT: str = os.getenv("STRIPE_PRO_PRODUCT", "").strip()  # prod_...
STRIPE_TEAM_PRODUCT: str = os.getenv("STRIPE_TEAM_PRODUCT", "").strip()
# Payment links people upgrade through, and the page where they manage a subscription
STRIPE_LINKS: dict[str, str] = {k: v for k, v in {
    "pro_monthly": os.getenv("STRIPE_LINK_PRO_MONTHLY", "").strip(),
    "pro_yearly": os.getenv("STRIPE_LINK_PRO_YEARLY", "").strip(),
    "team_monthly": os.getenv("STRIPE_LINK_TEAM_MONTHLY", "").strip(),
    "team_yearly": os.getenv("STRIPE_LINK_TEAM_YEARLY", "").strip(),
}.items() if v}
STRIPE_PORTAL_URL: str = os.getenv("STRIPE_PORTAL_URL", "").strip()

# Email, for telling people a board was shared with them. Off unless MAIL_BACKEND is set
MAIL_BACKEND: str = os.getenv("MAIL_BACKEND", "").strip().lower()  # "ses" or "smtp"
MAIL_FROM: str = os.getenv("MAIL_FROM", "").strip()  # e.g. Drawl <noreply@drawl.app>
AWS_REGION: str = os.getenv("AWS_REGION", "").strip() or "us-east-1"  # for ses; credentials come from AWS's usual places
SMTP_HOST: str = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "") or 587)
SMTP_USER: str = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
SMTP_SECURITY: str = os.getenv("SMTP_SECURITY", "").strip().lower() or "starttls"  # starttls, ssl or none
# Where links in emails point. Defaults to https://DOMAIN
PUBLIC_URL: str = (os.getenv("PUBLIC_URL", "").strip() or (f"https://{os.getenv('DOMAIN', '').strip()}" if os.getenv("DOMAIN", "").strip() else "")).rstrip("/")
