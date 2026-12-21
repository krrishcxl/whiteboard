from typing import Any

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from ..ai import AIError, build_prompt, generate, plan_changes
from ..auth import get_current_client
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..errors import bad_request, forbidden
from ..models import DrawIn, DrawOut, EventType
from .events import AI_CLIENT_ID, append_events, load_elements

router = APIRouter(prefix="/whiteboards", tags=["ai"])


async def _open(ref: str, client_id: str, db: aiosqlite.Connection) -> tuple[str, dict[str, dict[str, Any]]]:
    """Return the board's id and elements, marking those this person may not delete."""
    wb = await get_whiteboard(ref, db, client_id, need="editor")
    if not wb["can_use_agent"]:
        if not wb.get("site_ai", True):
            raise forbidden("A site admin has not given you the AI chat.")
        raise forbidden("The owner of this board has not given you the agent.")
    elements, _ = await load_elements(wb["id"], db)
    if wb["role"] != "owner":
        for el in elements.values():
            el["keep"] = el["created_by"] != client_id
    return wb["id"], elements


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
    wb_id, elements = await _open(id_or_slug, client_id, db)
    viewport = body.viewport.model_dump() if body.viewport else None
    try:
        message, raw_events = await generate(build_prompt(prompt, elements, viewport, body.history))
    except AIError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"code": "AI_ERROR", "message": str(exc), "details": {}},
        )

    # The board, or who may draw on it, may have changed while the model was working.
    wb_id, elements = await _open(wb_id, client_id, db)
    events, changes = plan_changes(raw_events, elements)
    if raw_events and not events:
        message = "The AI's answer contained nothing that could be drawn. Try rephrasing."
    if events:
        for ev in events:
            if ev.type == EventType.element_create:
                ev.payload["created_by"] = client_id
        # A separate author, so the requesting browser also receives the events over WebSocket.
        await append_events(wb_id, AI_CLIENT_ID, events, db)
    return DrawOut(message=message, changes=changes)
