"""Daily copies of the database, taken safely while the server is running."""
import asyncio
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from .config import BACKUP_DIR, BACKUP_KEEP, DATABASE_PATH

_PATTERN = "whiteboard-*.db"
_DAY = 24 * 3600


def back_up() -> Path:
    folder = Path(BACKUP_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"whiteboard-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    partial = target.with_suffix(".partial")
    os.close(os.open(partial, os.O_CREAT | os.O_WRONLY, 0o600))  # it holds password hashes
    source, copy = sqlite3.connect(DATABASE_PATH), sqlite3.connect(partial)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    partial.rename(target)
    for old in sorted(folder.glob(_PATTERN))[: -max(1, BACKUP_KEEP)]:
        old.unlink()
    return target


def _due() -> bool:
    newest = max((p.stat().st_mtime for p in Path(BACKUP_DIR).glob(_PATTERN)), default=0)
    return time.time() - newest >= _DAY


async def run_daily() -> None:
    while BACKUP_KEEP > 0:
        try:
            if _due():
                print(f"Backed up the database to {await asyncio.to_thread(back_up)}")
        except (OSError, sqlite3.Error) as exc:
            print(f"WARNING: database backup failed: {exc}")
        await asyncio.sleep(3600)
