"""Daily copies of the database, made with pg_dump while the server is running."""
import asyncio
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .config import BACKUP_DIR, BACKUP_KEEP, DATABASE_URL

_PATTERN = "whiteboard-*.dump"
_DAY = 24 * 3600


class BackupError(RuntimeError):
    pass


def _pg_dump(target: Path) -> None:
    where = conninfo_to_dict(DATABASE_URL)
    env = {**os.environ}
    if password := where.pop("password", None):
        env["PGPASSWORD"] = password  # not in the command, which anyone on the machine can list
    command = ["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--no-password",
               f"--file={target}", f"--dbname={make_conninfo(**where)}"]
    try:
        done = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except FileNotFoundError:
        raise BackupError("pg_dump is not installed. It comes with PostgreSQL's client tools.") from None
    if done.returncode:
        raise BackupError(f"pg_dump failed: {done.stderr.strip()}")


def back_up() -> Path:
    folder = Path(BACKUP_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"whiteboard-{datetime.now():%Y%m%d-%H%M%S-%f}.dump"
    partial = target.with_suffix(".partial")
    os.close(os.open(partial, os.O_CREAT | os.O_WRONLY, 0o600))  # it holds password hashes
    try:
        _pg_dump(partial)
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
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
        except (OSError, BackupError) as exc:
            print(f"WARNING: database backup failed: {exc}")
        await asyncio.sleep(3600)
