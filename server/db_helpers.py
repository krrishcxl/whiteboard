import json
import time
from datetime import datetime, timezone
from typing import Any, Optional

import aiosqlite

from .errors import forbidden, not_found

_RANK = {"viewer": 0, "commenter": 1, "editor": 2, "owner": 3}
_REFUSALS = {
    "commenter": "You can view this board but not comment on it.",
    "editor": "You can view this board but not change it.",
    "owner": "Only the owner of this board can do that.",
}


def row_to_wb(row: aiosqlite.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "slug": row["slug"],
        "title": row["title"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "owner_id": row["owner_id"],
        "visibility": row["visibility"],
        "link_role": row["link_role"],
        "metadata": json.loads(row["metadata"]),
    }


def with_access(row: aiosqlite.Row, client_id: str) -> Optional[dict[str, Any]]:
    """Add what this person may do to a board joined with their membership, or None if nothing.

    Someone invited by name to a shared board gets the better of the two roles. Site admins
    may do everything on every board; `as_admin` says when that is the only reason.
    """
    wb = row_to_wb(row)
    keys = row.keys()
    if "viewer_disabled" in keys and row["viewer_disabled"]:
        return None
    admin = "viewer_admin" in keys and bool(row["viewer_admin"])
    # The AI chat needs the board's leave and the site's: admins always have the site's
    ai = admin or "viewer_ai" not in keys or bool(row["viewer_ai"])
    wb["site_ai"] = ai  # so a refusal can say who said no
    if wb["owner_id"] == client_id:
        return {**wb, "role": "owner", "can_use_agent": ai}
    roles = [row["member_role"]] if row["member_role"] else []
    if wb["visibility"] != "private":
        roles.append(wb["link_role"])
    if admin:
        return {**wb, "role": "owner", "can_use_agent": True, "as_admin": True}
    if not roles:
        return None
    role = max(roles, key=_RANK.__getitem__)
    return {**wb, "role": role, "can_use_agent": ai and role == "editor" and bool(row["member_agent"])}


async def log_admin(
    db: aiosqlite.Connection, actor_id: Optional[str], actor_name: str, action: str,
    target_type: str, target_id: str, target_name: str, detail: str = "",
) -> None:
    """Record something a site admin did. The caller commits."""
    await db.execute(
        "INSERT INTO admin_log (ts, actor_id, actor_name, action, target_type, target_id, target_name, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), actor_id, actor_name, action, target_type, target_id, target_name, detail),
    )


_admin_visits: dict[tuple[str, str], float] = {}


async def _note_admin_visit(wb: dict[str, Any], client_id: str, db: aiosqlite.Connection) -> None:
    """Log, at most hourly, that an admin used a board only their admin rights let them in to."""
    now = time.monotonic()
    if now - _admin_visits.get((client_id, wb["id"]), -1e9) < 3600:
        return
    if len(_admin_visits) > 10_000:
        _admin_visits.clear()
    _admin_visits[(client_id, wb["id"])] = now
    async with db.execute(
        "SELECT (SELECT username FROM users WHERE id = ?), (SELECT username FROM users WHERE id = ?)",
        (client_id, wb["owner_id"]),
    ) as cur:
        actor, owner = await cur.fetchone()
    await log_admin(db, client_id, actor or "unknown", "board.open", "board", wb["id"], wb["title"], f"owned by {owner or 'nobody'}")
    await db.commit()


async def get_whiteboard(
    id_or_slug: str,
    db: aiosqlite.Connection,
    client_id: str,
    need: str = "viewer",
) -> dict[str, Any]:
    """Fetch a board by id (wb_…) or slug, refusing anyone whose role is below `need`."""
    column = "id" if id_or_slug.startswith("wb_") else "slug"
    async with db.execute(
        "SELECT w.*, m.role AS member_role, m.can_use_agent AS member_agent,"
        " v.is_admin AS viewer_admin, v.disabled_at AS viewer_disabled, v.can_use_ai AS viewer_ai FROM whiteboards w"
        " LEFT JOIN users v ON v.id = ?"
        " LEFT JOIN members m ON m.whiteboard_id = w.id AND m.user_id = ?"
        f" WHERE w.{column} = ? AND w.deleted_at IS NULL",
        (client_id, client_id, id_or_slug),
    ) as cur:
        row = await cur.fetchone()

    wb = with_access(row, client_id) if row else None
    if not wb:
        raise not_found("Whiteboard")  # don't reveal private board existence
    if _RANK[wb["role"]] < _RANK[need]:
        raise forbidden(_REFUSALS[need])
    if wb.pop("as_admin", False):
        await _note_admin_visit(wb, client_id, db)
    return wb
