import asyncio
import re
from typing import Literal

import aiosqlite
from fastapi import APIRouter, Depends, Query, Response
from fastapi.concurrency import run_in_threadpool

from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..render import render_png, render_svg
from .events import load_elements

router = APIRouter(prefix="/whiteboards", tags=["export"])

# Each render can need ~150 MB, so limit how many run at once
_slots = asyncio.Semaphore(2)


@router.get(
    "/{id_or_slug}/export",
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}, "description": "The board as an image"}},
)
async def export_board(
    id_or_slug: str,
    format: Literal["png", "svg"] = "png",
    scale: float = Query(default=1, ge=0.1, le=4, description="PNG pixels per board unit; reduced for very large boards"),
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> Response:
    """Export the whole board as an image on a white background.

    The X-Board-X, X-Board-Y and X-Board-Scale headers map image pixels back to the board:
    board x = pixel x / scale + X-Board-X, and likewise for y.
    """
    wb = await get_whiteboard(id_or_slug, db, client_id)
    elements_map, seq = await load_elements(wb["id"], db)
    elements = list(elements_map.values())
    async with _slots:
        if format == "svg":
            content, view = await run_in_threadpool(render_svg, elements)
        else:
            content, view = await run_in_threadpool(render_png, elements, scale)

    name = re.sub(r"[^A-Za-z0-9_-]+", "-", wb["slug"]).strip("-") or "whiteboard"
    return Response(
        content,
        media_type="image/svg+xml" if format == "svg" else "image/png",
        headers={
            "Content-Disposition": f'inline; filename="{name}.{format}"',
            "Cache-Control": "no-cache",
            "X-Board-Seq": str(seq),
            "X-Board-X": f"{view['x']:.2f}",
            "X-Board-Y": f"{view['y']:.2f}",
            "X-Board-Scale": f"{view['scale']:.6g}",
        },
    )
