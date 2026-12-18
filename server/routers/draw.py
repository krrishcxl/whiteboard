from typing import Any

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from ..ai import AIError, build_prompt, generate, plan_changes
from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..errors import bad_request
from ..models import DrawIn, DrawOut
from .events import append_events, load_elements

router = APIRouter(prefix="/whiteboards", tags=["ai"])

# Separate author, so the requesting browser also receives the events over WebSocket.
_AI_CLIENT_ID = "ai-artist"


@router.post("/{id_or_slug}/draw", response_model=DrawOut)
async def draw(
    id_or_slug: str,
    body: DrawIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> DrawOut:
    """Draw on (or edit) a board from a plain-English chat message."""
    prompt = body.prompt.strip()
    if not prompt:
        raise bad_request("Prompt is empty.")
    wb_id: str = (await get_whiteboard(id_or_slug, db, client_id))["id"]

    elements, _ = await load_elements(wb_id, db)
    viewport = body.viewport.model_dump() if body.viewport else None
    try:
        message, raw_events = await generate(build_prompt(prompt, elements, viewport, body.history))
    except AIError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"code": "AI_ERROR", "message": str(exc), "details": {}},
        )

    # The board may have changed while the model was working.
    elements, _ = await load_elements(wb_id, db)
    events, changes = plan_changes(raw_events, elements)
    if raw_events and not events:
        message = "The AI's answer contained nothing that could be drawn. Try rephrasing."
    if events:
        await append_events(wb_id, _AI_CLIENT_ID, events, db)
    return DrawOut(message=message, changes=changes)
