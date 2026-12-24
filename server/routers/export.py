import asyncio
import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.concurrency import run_in_threadpool

from ..auth import get_current_client
from ..database import Db, WithDb
from ..db_helpers import get_whiteboard
from ..render import MAX_SIDE, render_png, render_svg
from .events import load_elements
from .images import image_ids, load_images

router = APIRouter(prefix="/whiteboards", tags=["export"])

# Each render can need ~150 MB, so limit how many run at once
_slots = asyncio.Semaphore(2)


def _etag(seq: int, *options: object) -> str:
    return '"' + "-".join(map(str, (seq, *options))) + '"'


@router.get(
    "/{id_or_slug}/export",
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}, "description": "The board as an image"}},
)
async def export_board(
    id_or_slug: str,
    format: Literal["png", "svg"] = "png",
    scale: float = Query(default=1, ge=0.1, le=4, description="PNG pixels per board unit; reduced for very large boards"),
    max_side: int = Query(default=MAX_SIDE, ge=16, le=MAX_SIDE, description="Longest side of the PNG in pixels, e.g. for a preview"),
    if_none_match: Optional[str] = Header(default=None),
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> Response:
    """Export the whole board as an image on a white background.

    The X-Board-X, X-Board-Y and X-Board-Scale headers map image pixels back to the board:
    board x = pixel x / scale + X-Board-X, and likewise for y.
    """
    wb = await get_whiteboard(id_or_slug, db, client_id)
    async with db.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE whiteboard_id = %s", (wb["id"],)) as cur:
        latest = (await cur.fetchone())[0]
    if if_none_match and if_none_match.removeprefix("W/") == _etag(latest, format, scale, max_side):
        return Response(status_code=304, headers={"ETag": if_none_match, "Cache-Control": "private, no-cache"})

    elements_map, seq = await load_elements(wb["id"], db)
    elements = list(elements_map.values())
    await db.release()  # drawing it is slow, and may wait its turn
    async with _slots:
        images = await load_images(wb["id"], image_ids(elements), db)
        await db.release()
        if format == "svg":
            content, view = await run_in_threadpool(render_svg, elements, images)
        else:
            content, view = await run_in_threadpool(render_png, elements, scale, max_side, images)

    name = re.sub(r"[^A-Za-z0-9_-]+", "-", wb["slug"]).strip("-") or "whiteboard"
    return Response(
        content,
        media_type="image/svg+xml" if format == "svg" else "image/png",
        headers={
            "Content-Disposition": f'inline; filename="{name}.{format}"',
            "Cache-Control": "private, no-cache",
            "ETag": _etag(seq, format, scale, max_side),
            "X-Board-Seq": str(seq),
            "X-Board-X": f"{view['x']:.2f}",
            "X-Board-Y": f"{view['y']:.2f}",
            "X-Board-Scale": f"{view['scale']:.6g}",
        },
    )
