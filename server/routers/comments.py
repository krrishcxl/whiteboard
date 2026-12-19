"""Comments pinned to spots on a board.

They are kept apart from the drawing, so people who may comment need not be able to edit.
Connected browsers are only told that something changed, and then fetch the comments again.
"""
import uuid
from datetime import datetime, timezone
from typing import Any

import aiosqlite
from fastapi import APIRouter, Depends

from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..errors import bad_request, forbidden, not_found
from ..models import CommentIn, CommentOut, ReplyIn, ResolveIn, ThreadOut
from ..pubsub import COMMENTS_CHANGED, pubsub

router = APIRouter(prefix="/whiteboards", tags=["comments"])

_MAX_COMMENTS = 5000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _changed(wb_id: str, db: aiosqlite.Connection) -> None:
    await db.commit()
    await pubsub.publish(wb_id, {"type": COMMENTS_CHANGED})


async def _find(comment_id: str, wb_id: str, db: aiosqlite.Connection) -> aiosqlite.Row:
    async with db.execute("SELECT * FROM comments WHERE id = ? AND whiteboard_id = ?", (comment_id, wb_id)) as cur:
        row = await cur.fetchone()
    if not row or row["deleted_at"]:
        raise not_found("Comment")
    return row


async def _add(wb_id: str, thread_id: str | None, x: float, y: float, body: str, client_id: str, db: aiosqlite.Connection) -> str:
    async with db.execute("SELECT COUNT(*) FROM comments WHERE whiteboard_id = ?", (wb_id,)) as cur:
        if (await cur.fetchone())[0] >= _MAX_COMMENTS:
            raise bad_request("This board has no room for more comments.")
    comment_id = "cmt_" + uuid.uuid4().hex
    await db.execute(
        "INSERT INTO comments (id, whiteboard_id, thread_id, x, y, author_id, body, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (comment_id, wb_id, thread_id or comment_id, x, y, client_id, body, _now()),
    )
    await _changed(wb_id, db)
    return comment_id


@router.get("/{id_or_slug}/comments", response_model=list[ThreadOut])
async def list_comments(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> list[ThreadOut]:
    """Every thread on the board, oldest first. The first comment of a thread gives it its id and place."""
    wb_id: str = (await get_whiteboard(id_or_slug, db, client_id))["id"]
    async with db.execute(
        "SELECT c.*, u.username FROM comments c LEFT JOIN users u ON u.id = c.author_id"
        " WHERE c.whiteboard_id = ? ORDER BY c.created_at, c.rowid",
        (wb_id,),
    ) as cur:
        rows = await cur.fetchall()
    threads: dict[str, dict[str, Any]] = {
        r["id"]: {"id": r["id"], "x": r["x"], "y": r["y"], "resolved": bool(r["resolved_at"]), "comments": []}
        for r in rows if r["id"] == r["thread_id"]
    }
    for r in rows:
        first = r["id"] == r["thread_id"]
        if r["deleted_at"] and not first:
            continue
        # A deleted first comment stays as an empty place-holder while there are replies to it
        gone = bool(r["deleted_at"])
        threads[r["thread_id"]]["comments"].append(CommentOut(
            id=r["id"], author_id=r["author_id"], author=r["username"] or "unknown",
            body="" if gone else r["body"], deleted=gone, created_at=r["created_at"], edited_at=r["edited_at"],
        ))
    return [ThreadOut(**t) for t in threads.values() if any(not c.deleted for c in t["comments"])]


@router.post("/{id_or_slug}/comments", status_code=201)
async def start_thread(
    id_or_slug: str,
    body: CommentIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict[str, str]:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="commenter")
    return {"id": await _add(wb["id"], None, body.x, body.y, body.body, client_id, db)}


@router.post("/{id_or_slug}/comments/{thread_id}/replies", status_code=201)
async def reply(
    id_or_slug: str,
    thread_id: str,
    body: ReplyIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict[str, str]:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="commenter")
    # The first comment may have been deleted, as long as something is left in the thread
    async with db.execute(
        "SELECT x, y FROM comments WHERE id = ? AND thread_id = id AND whiteboard_id = ? AND EXISTS"
        " (SELECT 1 FROM comments r WHERE r.thread_id = comments.id AND r.deleted_at IS NULL)",
        (thread_id, wb["id"]),
    ) as cur:
        first = await cur.fetchone()
    if not first:
        raise not_found("Comment")
    return {"id": await _add(wb["id"], thread_id, first["x"], first["y"], body.body, client_id, db)}


@router.patch("/{id_or_slug}/comments/{comment_id}", status_code=204)
async def edit_comment(
    id_or_slug: str,
    comment_id: str,
    body: ReplyIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="commenter")
    comment = await _find(comment_id, wb["id"], db)
    if comment["author_id"] != client_id:
        raise forbidden("You can only edit your own comments.")
    await db.execute("UPDATE comments SET body = ?, edited_at = ? WHERE id = ?", (body.body, _now(), comment_id))
    await _changed(wb["id"], db)


@router.put("/{id_or_slug}/comments/{thread_id}/resolved", status_code=204)
async def resolve_thread(
    id_or_slug: str,
    thread_id: str,
    body: ResolveIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    """Close or reopen a thread. The person who started it, editors and the owner can."""
    wb = await get_whiteboard(id_or_slug, db, client_id, need="commenter")
    async with db.execute(
        "SELECT author_id FROM comments WHERE id = ? AND thread_id = id AND whiteboard_id = ?", (thread_id, wb["id"])
    ) as cur:
        first = await cur.fetchone()
    if not first:
        raise not_found("Comment")
    if wb["role"] == "commenter" and first["author_id"] != client_id:
        raise forbidden("Only the person who started this, or someone who can edit the board, can do that.")
    await db.execute("UPDATE comments SET resolved_at = ? WHERE id = ?", (_now() if body.resolved else None, thread_id))
    await _changed(wb["id"], db)


@router.delete("/{id_or_slug}/comments/{comment_id}", status_code=204)
async def delete_comment(
    id_or_slug: str,
    comment_id: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    """Delete your own comment or, as the owner, anyone's. Replies by others stay."""
    wb = await get_whiteboard(id_or_slug, db, client_id, need="commenter")
    comment = await _find(comment_id, wb["id"], db)
    if comment["author_id"] != client_id and wb["role"] != "owner":
        raise forbidden("Only the board's owner can delete other people's comments.")
    await db.execute("UPDATE comments SET deleted_at = ?, body = '' WHERE id = ?", (_now(), comment_id))
    await _changed(wb["id"], db)
