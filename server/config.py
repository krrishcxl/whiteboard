import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

# Walk up from this file to find a .env (works from any cwd)
load_dotenv(Path(__file__).parent.parent / ".env")

SECRET_KEY: str = os.getenv("SECRET_KEY", "")
if SECRET_KEY in ("", "change-me-to-a-random-secret", "dev-secret-change-in-production"):
    # These values are public, so anyone could sign their own tokens with them
    SECRET_KEY = secrets.token_urlsafe(48)
    print("WARNING: SECRET_KEY is not set in .env. Using a temporary one until the next restart.")
ALGORITHM: str = "HS256"
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "whiteboard.db")
# Turns on the chat panel and the endpoint behind it, which spends AI credit
AI_ENABLED: bool = os.getenv("AI_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")
AI_MODEL: str = os.getenv("WB_MODEL", "gpt-4o")
MAX_EVENTS_PER_BATCH: int = 500
