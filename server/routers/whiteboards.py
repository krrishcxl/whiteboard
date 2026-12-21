import json
import re
import uuid
from datetime import datetime, timezone
from typing import Literal

import aiosqlite
from fastapi import APIRouter, Depends, Query
from slugify import slugify

from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard, with_access
from ..errors import conflict
from ..models import WhiteboardCreate, WhiteboardListItem, WhiteboardListOut, WhiteboardOut, WhiteboardUpdate
from ..pubsub import ACCESS_CHANGED, pubsub

router = APIRouter(prefix="/whiteboards", tags=["whiteboards"])

_SORT_COLS = {"updated_at", "created_at", "title"}


def _make_slug(title: str, wb_id: str) -> str:
    base = slugify(title)[:50] or "board"
    return f"{base}-{wb_id[3:19]}"


@router.post("", status_code=201, response_model=WhiteboardOut)
async def create_whiteboard(
    body: WhiteboardCreate,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> WhiteboardOut:
    wb_id = "wb_" + uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    slug = body.slug or _make_slug(body.title, wb_id)

    try:
        await db.execute(
            "INSERT INTO whiteboards (id, slug, title, created_at, updated_at, owner_id, visibility, link_role, metadata)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (wb_id, slug, body.title, now, now, client_id, body.visibility.value, body.link_role, json.dumps(body.metadata)),
        )
        await db.commit()
    except aiosqlite.IntegrityError:
        raise conflict(f"Slug '{slug}' is already taken.")

    return WhiteboardOut(
        id=wb_id, slug=slug, title=body.title,
        created_at=now, updated_at=now,
        owner_id=client_id, visibility=body.visibility.value, link_role=body.link_role,
        metadata=body.metadata, role="owner", can_use_agent=True,
    )


@router.get("", response_model=WhiteboardListOut)
async def list_whiteboards(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    sort: str = Query(default="updated_at:desc"),
    scope: Literal["all", "mine", "shared"] = "all",
    q: str = Query(default="", max_length=200, description="Only boards with this text in their title"),
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> WhiteboardListOut:
    parts = sort.split(":")
    col = parts[0] if parts[0] in _SORT_COLS else "updated_at"
    direction = "DESC" if len(parts) < 2 or parts[1].lower() != "asc" else "ASC"
    offset = (page - 1) * per_page

    # Link-shared boards of other people are left out until you have opened the link
    mine = "w.owner_id = :user"
    shared = (
        "w.owner_id IS NOT :user AND (m.role IS NOT NULL OR w.visibility = 'public' OR (w.visibility = 'link-shared' AND EXISTS"
        " (SELECT 1 FROM visits v WHERE v.user_id = :user AND v.whiteboard_id = w.id)))"
    )
    base_where = "w.deleted_at IS NULL AND " + {"mine": mine, "shared": shared, "all": f"({mine} OR {shared})"}[scope]
    params: dict = {"user": client_id, "limit": per_page, "offset": offset}
    if q.strip():
        base_where += r" AND w.title LIKE :q ESCAPE '\'"
        params["q"] = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"

    members = " LEFT JOIN members m ON m.whiteboard_id = w.id AND m.user_id = :user"
    async with db.execute(f"SELECT COUNT(*) FROM whiteboards w{members} WHERE {base_where}", params) as cur:
        total = (await cur.fetchone())[0]

    async with db.execute(
        "SELECT w.*, u.username AS owner_name, m.role AS member_role, m.can_use_agent AS member_agent,"
        " v.is_admin AS viewer_admin, v.can_use_ai AS viewer_ai"
        f" FROM whiteboards w LEFT JOIN users u ON u.id = w.owner_id LEFT JOIN users v ON v.id = :user{members}"
        f" WHERE {base_where} ORDER BY w.{col} {direction}, w.id LIMIT :limit OFFSET :offset",
        params,
    ) as cur:
        rows = await cur.fetchall()

    total_pages = max(1, (total + per_page - 1) // per_page)
    return WhiteboardListOut(
        data=[WhiteboardListItem(**with_access(r, client_id), owner_name=r["owner_name"]) for r in rows],
        pagination={"page": page, "per_page": per_page, "total": total, "total_pages": total_pages},
    )


@router.get("/{id_or_slug}", response_model=WhiteboardOut)
async def get_wb(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> WhiteboardOut:
    return WhiteboardOut(**await get_whiteboard(id_or_slug, db, client_id))


@router.patch("/{id_or_slug}", response_model=WhiteboardOut)
async def update_wb(
    id_or_slug: str,
    body: WhiteboardUpdate,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> WhiteboardOut:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="owner")

    now = datetime.now(timezone.utc).isoformat()
    cols: dict = {"updated_at": now}
    if body.title is not None:
        cols["title"] = body.title
    if body.slug is not None:
        cols["slug"] = body.slug
    if body.visibility is not None:
        cols["visibility"] = body.visibility.value
    if body.link_role is not None:
        cols["link_role"] = body.link_role
    if body.metadata is not None:
        cols["metadata"] = json.dumps(body.metadata)

    set_clause = ", ".join(f"{k} = ?" for k in cols)
    try:
        await db.execute(
            f"UPDATE whiteboards SET {set_clause} WHERE id = ?",
            [*cols.values(), wb["id"]],
        )
        await db.commit()
    except aiosqlite.IntegrityError:
        raise conflict(f"Slug '{body.slug}' is already taken.")
    if body.visibility is not None or body.link_role is not None:
        await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})

    return WhiteboardOut(**await get_whiteboard(wb["id"], db, client_id))


@router.delete("/{id_or_slug}", status_code=204)
async def delete_wb(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="owner")

    now = datetime.now(timezone.utc).isoformat()
    await db.execute("UPDATE whiteboards SET deleted_at = ? WHERE id = ?", (now, wb["id"]))
    await db.commit()
    await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})
