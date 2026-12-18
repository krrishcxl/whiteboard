import os
from pathlib import Path

from dotenv import load_dotenv

# Walk up from this file to find a .env (works from any cwd)
load_dotenv(Path(__file__).parent.parent / ".env")

SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
ALGORITHM: str = "HS256"
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "whiteboard.db")
AI_MODEL: str = os.getenv("WB_MODEL", "gpt-4o")
MAX_EVENTS_PER_BATCH: int = 500
