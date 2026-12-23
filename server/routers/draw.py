from typing import Any

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from .. import plans, settings
from ..ai import AIError, build_prompt, generate, plan_changes
from ..auth import User, get_current_user
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..errors import bad_request, forbidden
from ..models import AIUsageOut, DrawIn, DrawOut, EventType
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


def usage_out(acct: dict) -> AIUsageOut:
    lim: plans.Limits = acct["limits"]
    return AIUsageOut(
        plan=acct["plan"], unlimited=acct["unlimited"], chats=acct["chats"], chat_limit=lim.chats,
        tokens=acct["tokens"], token_limit=lim.tokens,
    )


@router.post("/{id_or_slug}/draw", response_model=DrawOut)
async def draw(
    id_or_slug: str,
    body: DrawIn,
    user: User = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
) -> DrawOut:
    """Draw on (or edit) a board from a plain-English chat message.

    Each message is one AI chat from the plan's monthly allowance. It is refused with
    AI_LIMIT (429) once the month's chats or tokens are used up.
    """
    if not settings.chat_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    client_id = user.id
    prompt = body.prompt.strip()
    if not prompt:
        raise bad_request("Prompt is empty.")
    wb_id, elements = await _open(id_or_slug, client_id, db)
    viewport = body.viewport.model_dump() if body.viewport else None

    acct = await plans.account(client_id, db)
    lim: plans.Limits = acct["limits"]
    if not acct["unlimited"] and await plans.paused(db):
        raise HTTPException(status_code=503, detail={
            "code": "AI_PAUSED", "message": plans.PAUSED_MESSAGE.format(plans._next_month()), "details": {},
        })
    if not await plans.reserve(client_id, lim, acct["unlimited"], db):
        raise HTTPException(status_code=429, detail={
            "code": "AI_LIMIT", "message": plans.limit_message(acct),
            "details": {"usage": usage_out(acct).model_dump()},
        })
    try:
        message, raw_events, used = await generate(
            build_prompt(prompt, elements, viewport, body.history, max_tokens=lim.max_in), lim.max_out,
        )
    except AIError as exc:
        await plans.settle(client_id, exc.used, db)
        raise HTTPException(
            status_code=exc.status,
            detail={"code": "AI_ERROR", "message": str(exc), "details": {}},
        )
    except BaseException:
        await plans.settle(client_id, None, db)
        raise
    await plans.settle(client_id, used, db)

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
    return DrawOut(message=message, changes=changes, usage=usage_out(await plans.account(client_id, db)))
