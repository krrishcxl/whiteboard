import json
import uuid
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Depends, Query
from slugify import slugify

from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard, row_to_wb
from ..errors import conflict, forbidden
from ..models import WhiteboardCreate, WhiteboardListOut, WhiteboardOut, WhiteboardUpdate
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
            "INSERT INTO whiteboards (id, slug, title, created_at, updated_at, owner_id, visibility, metadata)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (wb_id, slug, body.title, now, now, client_id, body.visibility.value, json.dumps(body.metadata)),
        )
        await db.commit()
    except aiosqlite.IntegrityError:
        raise conflict(f"Slug '{slug}' is already taken.")

    return WhiteboardOut(
        id=wb_id, slug=slug, title=body.title,
        created_at=now, updated_at=now,
        owner_id=client_id, visibility=body.visibility.value,
        metadata=body.metadata,
    )


@router.get("", response_model=WhiteboardListOut)
async def list_whiteboards(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    sort: str = Query(default="updated_at:desc"),
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> WhiteboardListOut:
    parts = sort.split(":")
    col = parts[0] if parts[0] in _SORT_COLS else "updated_at"
    direction = "DESC" if len(parts) < 2 or parts[1].lower() != "asc" else "ASC"
    offset = (page - 1) * per_page

    # Link-shared boards of other people are left out: you need the link to find those
    base_where = "deleted_at IS NULL AND (visibility = 'public' OR owner_id = ?)"

    async with db.execute(f"SELECT COUNT(*) FROM whiteboards WHERE {base_where}", (client_id,)) as cur:
        total = (await cur.fetchone())[0]

    async with db.execute(
        f"SELECT * FROM whiteboards WHERE {base_where} ORDER BY {col} {direction} LIMIT ? OFFSET ?",
        (client_id, per_page, offset),
    ) as cur:
        rows = await cur.fetchall()

    total_pages = max(1, (total + per_page - 1) // per_page)
    return WhiteboardListOut(
        data=[WhiteboardOut(**row_to_wb(r)) for r in rows],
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
    wb = await get_whiteboard(id_or_slug, db, client_id)
    if wb["owner_id"] != client_id:
        raise forbidden("Only the owner can update this whiteboard.")

    now = datetime.now(timezone.utc).isoformat()
    cols: dict = {"updated_at": now}
    if body.title is not None:
        cols["title"] = body.title
    if body.slug is not None:
        cols["slug"] = body.slug
    if body.visibility is not None:
        cols["visibility"] = body.visibility.value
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
    if body.visibility is not None:
        await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})

    async with db.execute("SELECT * FROM whiteboards WHERE id = ?", (wb["id"],)) as cur:
        row = await cur.fetchone()
    return WhiteboardOut(**row_to_wb(row))


@router.delete("/{id_or_slug}", status_code=204)
async def delete_wb(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    wb = await get_whiteboard(id_or_slug, db, client_id)
    if wb["owner_id"] != client_id:
        raise forbidden("Only the owner can delete this whiteboard.")

    now = datetime.now(timezone.utc).isoformat()
    await db.execute("UPDATE whiteboards SET deleted_at = ? WHERE id = ?", (now, wb["id"]))
    await db.commit()
    await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})
