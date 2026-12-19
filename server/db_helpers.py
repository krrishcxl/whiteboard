import json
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

    Someone invited by name to a shared board gets the better of the two roles.
    """
    wb = row_to_wb(row)
    if wb["owner_id"] == client_id:
        return {**wb, "role": "owner", "can_use_agent": True}
    roles = [row["member_role"]] if row["member_role"] else []
    if wb["visibility"] != "private":
        roles.append(wb["link_role"])
    if not roles:
        return None
    role = max(roles, key=_RANK.__getitem__)
    return {**wb, "role": role, "can_use_agent": role == "editor" and bool(row["member_agent"])}


async def get_whiteboard(
    id_or_slug: str,
    db: aiosqlite.Connection,
    client_id: str,
    need: str = "viewer",
) -> dict[str, Any]:
    """Fetch a board by id (wb_…) or slug, refusing anyone whose role is below `need`."""
    column = "id" if id_or_slug.startswith("wb_") else "slug"
    async with db.execute(
        "SELECT w.*, m.role AS member_role, m.can_use_agent AS member_agent FROM whiteboards w"
        " LEFT JOIN members m ON m.whiteboard_id = w.id AND m.user_id = ?"
        f" WHERE w.{column} = ? AND w.deleted_at IS NULL",
        (client_id, id_or_slug),
    ) as cur:
        row = await cur.fetchone()

    wb = with_access(row, client_id) if row else None
    if not wb:
        raise not_found("Whiteboard")  # don't reveal private board existence
    if _RANK[wb["role"]] < _RANK[need]:
        raise forbidden(_REFUSALS[need])
    return wb
