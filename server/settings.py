"""AI settings a site admin can change from the web page, over the ones in .env.

They live in a JSON file beside the database (SETTINGS_PATH), readable only by the
server, not in the database: database copies go to backups and S3, and API keys
should not. The file gets the same protection as .env.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from .config import AI_ENABLED, AI_MODEL, AI_MONTHLY_BUDGET, AI_PRICE_IN, AI_PRICE_OUT, DATABASE_PATH

PATH = Path(os.getenv("SETTINGS_PATH") or Path(DATABASE_PATH).parent / "settings.json")
_values: dict[str, Any] = {}


def load() -> None:
    _values.clear()
    try:
        _values.update(json.loads(PATH.read_text()))
    except FileNotFoundError:
        pass
    except ValueError:
        print(f"WARNING: {PATH} is not valid JSON; using .env for AI settings")


def save(changes: dict[str, Any]) -> None:
    """Change settings. None removes one, so .env applies again."""
    new = {**_values, **changes}
    new = {k: v for k, v in new.items() if v is not None}
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(new, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, PATH)
    _values.clear()
    _values.update(new)


def _get(name: str, default: Any) -> Any:
    return _values.get(name, default)


def chat_enabled() -> bool:
    return bool(_get("ai_enabled", AI_ENABLED))


def model() -> str:
    return _get("model", None) or AI_MODEL


def provider(name: Optional[str] = None) -> str:
    return "anthropic" if (name or model()).startswith("claude-") else "openai"


def key(which: Optional[str] = None) -> str:
    which = which or provider()
    env = os.getenv("ANTHROPIC_API_KEY" if which == "anthropic" else "OPENAI_API_KEY", "").strip()
    return _get(f"{which}_key", "") or env


def key_source(which: str) -> Optional[str]:
    """Where a key comes from: "site" (set on the web page), "env", or None."""
    if _get(f"{which}_key", ""):
        return "site"
    return "env" if key(which) else None


def chat_ready() -> bool:
    """On, with a key for the model's provider."""
    return chat_enabled() and bool(key())


def budget() -> float:
    return float(_get("budget", AI_MONTHLY_BUDGET))


def prices() -> tuple[float, float]:
    return float(_get("price_in", AI_PRICE_IN)), float(_get("price_out", AI_PRICE_OUT))


load()
