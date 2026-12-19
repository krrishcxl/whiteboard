from pathlib import Path

import aiosqlite
from .config import DATABASE_PATH

_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS whiteboards (
    id          TEXT PRIMARY KEY,
    slug        TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    owner_id    TEXT,
    visibility  TEXT NOT NULL DEFAULT 'private',
    metadata    TEXT NOT NULL DEFAULT '{}',
    deleted_at  TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id             TEXT PRIMARY KEY,
    whiteboard_id  TEXT NOT NULL,
    seq            INTEGER NOT NULL,
    ts             TEXT NOT NULL,
    client_id      TEXT NOT NULL,
    type           TEXT NOT NULL,
    payload        TEXT NOT NULL,
    UNIQUE(whiteboard_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_events_wb_seq ON events(whiteboard_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_wb_ts  ON events(whiteboard_id, ts);
"""


async def init_db() -> None:
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.executescript(_SCHEMA)
        await db.commit()


async def get_db():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON")
        yield db
