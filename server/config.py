import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

# Walk up from this file to find a .env (works from any cwd)
load_dotenv(Path(__file__).parent.parent / ".env")


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


# For production: only serve https, and mark the session cookie as https-only
REQUIRE_HTTPS: bool = _flag("REQUIRE_HTTPS")
# Lets anyone who can reach the server create an account
ALLOW_SIGNUP: bool = _flag("ALLOW_SIGNUP")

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
DATABASE_PATH: str = os.getenv("DATABASE_PATH") or "whiteboard.db"
BACKUP_DIR: str = os.getenv("BACKUP_DIR") or str(Path(DATABASE_PATH).parent / "backups")
BACKUP_KEEP: int = int(os.getenv("BACKUP_KEEP") or 14)  # daily copies to keep; 0 turns them off
# Turns on the chat panel and the endpoint behind it, which spends AI credit
AI_ENABLED: bool = _flag("AI_ENABLED")
AI_MODEL: str = os.getenv("WB_MODEL", "gpt-4o")
MAX_EVENTS_PER_BATCH: int = 500
