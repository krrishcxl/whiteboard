import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool

from ..auth import get_current_client
from ..database import Db, WithDb
from ..db_helpers import get_whiteboard
from ..errors import not_found, too_large, unprocessable
from ..images import MAX_BOARD_BYTES, MAX_UPLOAD, BadImage, clean
from ..models import ImageOut

router = APIRouter(prefix="/whiteboards", tags=["images"])

_slots = asyncio.Semaphore(2)  # decoding a large image needs up to ~200 MB


async def _read_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_UPLOAD:
            raise too_large(f"Images can be up to {MAX_UPLOAD // 1024 // 1024} MB.")
    return bytes(body)


@router.post(
    "/{id_or_slug}/images",
    status_code=201,
    response_model=ImageOut,
    openapi_extra={"requestBody": {"required": True, "content": {"image/*": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def add_image(
    id_or_slug: str,
    request: Request,
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> ImageOut:
    """Store an image for use on this board. Send the file itself as the request body.

    To show it, create an element of type `image` with the returned id.
    """
    wb_id: str = (await get_whiteboard(id_or_slug, db, client_id, need="editor"))["id"]
    await db.release()  # the upload can be slow
    body = await _read_body(request)
    async with _slots:
        try:
            data, media_type, width, height = await run_in_threadpool(clean, body)
        except BadImage as exc:
            raise unprocessable(str(exc))

    async with db.execute("SELECT COALESCE(SUM(LENGTH(data)), 0) FROM images WHERE whiteboard_id = %s", (wb_id,)) as cur:
        used = (await cur.fetchone())[0]
    if used + len(data) > MAX_BOARD_BYTES:
        raise too_large("This board has no room for more images.")
    image_id = "img_" + uuid.uuid4().hex
    await db.execute(
        "INSERT INTO images (id, whiteboard_id, media_type, data, created_by, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
        (image_id, wb_id, media_type, data, client_id, datetime.now(timezone.utc).isoformat()),
    )
    await db.commit()
    return ImageOut(id=image_id, width=width, height=height)


@router.get("/{id_or_slug}/images/{image_id}", response_class=Response)
async def get_image(
    id_or_slug: str,
    image_id: str,
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> Response:
    wb_id: str = (await get_whiteboard(id_or_slug, db, client_id))["id"]
    found = await load_images(wb_id, [image_id], db)
    if image_id not in found:
        raise not_found("Image")
    data, media_type = found[image_id]
    return Response(data, media_type=media_type, headers={
        "Cache-Control": "private, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    })


async def load_images(wb_id: str, ids: Iterable[str], db: Db) -> dict[str, tuple[bytes, str]]:
    """Return {id: (bytes, media type)} for those of the ids that belong to the board."""
    found = {}
    for image_id in set(ids):
        async with db.execute(
            "SELECT data, media_type FROM images WHERE id = %s AND whiteboard_id = %s", (image_id, wb_id)
        ) as cur:
            row = await cur.fetchone()
        if row:
            found[image_id] = (row[0], row[1])
    return found


def image_ids(elements: Iterable[dict[str, Any]]) -> list[str]:
    ids = (el["data"].get("image") for el in elements
           if el.get("type") == "image" and not el.get("deleted") and isinstance(el.get("data"), dict))
    return [i for i in ids if isinstance(i, str) and "\0" not in i]  # PostgreSQL cannot look for a NUL
