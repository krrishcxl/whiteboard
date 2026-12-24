import asyncio
import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import psycopg
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from ..auth import read_token, user_for_token
from ..database import open_db
from ..db_helpers import get_whiteboard
from ..models import EventsBatchIn
from ..pubsub import ACCESS_CHANGED, pubsub
from .events import append_events, check_events

router = APIRouter(tags=["websocket"])

_PING_INTERVAL = 30  # seconds
_SIGN_IN, _NO_BOARD = 4001, 4004  # close codes the browser acts on


async def _find_board(ref: str, user_id: str) -> Optional[dict[str, Any]]:
    async with open_db() as db:
        try:
            return await get_whiteboard(ref, db, user_id)  # enforces visibility
        except (HTTPException, psycopg.DataError):  # DataError: the address has a NUL in it
            return None


async def _signed_out(websocket: WebSocket, token: str) -> bool:
    """Close the connection if this session has ended (signed out everywhere, or turned off)."""
    async with open_db() as db:
        if await user_for_token(token, db):
            return False
    await websocket.close(code=_SIGN_IN, reason="sign in required")
    return True


async def _close_gone(websocket: WebSocket, token: str) -> None:
    """The board is out of reach: say whether signing in again would help."""
    async with open_db() as db:
        signed_in = await user_for_token(token, db)
    if signed_in:
        await websocket.close(code=_NO_BOARD, reason="no longer shared")
    else:  # signed out everywhere, or turned off
        await websocket.close(code=_SIGN_IN, reason="sign in required")


@router.websocket("/whiteboards/{id_or_slug}/ws")
async def whiteboard_ws(
    websocket: WebSocket,
    id_or_slug: str,
    token: Optional[str] = Query(default=None),
) -> None:
    try:
        token = token or read_token(websocket)
    except HTTPException:  # opened by another website
        await websocket.close(code=1008)
        return

    async with open_db() as db:
        user = await user_for_token(token, db)
    # A browser only sees the close code of an accepted connection, so accept even to refuse
    if not user:
        await websocket.accept()
        await websocket.close(code=_SIGN_IN, reason="sign in required")
        return
    wb = await _find_board(id_or_slug, user.id)
    if not wb:  # or turned off just now
        await websocket.accept()
        await _close_gone(websocket, token)
        return

    wb_id: str = wb["id"]
    if wb["owner_id"] != user.id:
        async with open_db() as db:
            await db.execute(
                "INSERT INTO visits (user_id, whiteboard_id, visited_at) VALUES (%s, %s, %s)"
                " ON CONFLICT (user_id, whiteboard_id) DO UPDATE SET visited_at = excluded.visited_at",
                (user.id, wb_id, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()
    conn_id = uuid.uuid4().hex
    # Listen before accepting: the page loads the comments as soon as the connection opens, and
    # would not hear of one added after that. Also before replaying, so no event is missed
    queue = pubsub.subscribe(wb_id)
    try:
        await websocket.accept()
        # Signed out, turned off, or the board deleted or unshared since the checks above?
        # That news came before we listened, so look again
        if await _signed_out(websocket, token):
            return
        fresh = await _find_board(wb_id, user.id)
        if not fresh:
            await _close_gone(websocket, token)
            return
        await _serve(websocket, fresh, user.id, user.username, conn_id, queue, token)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        pubsub.unsubscribe(wb_id, queue)


async def _serve(
    websocket: WebSocket, wb: dict[str, Any], user_id: str, username: str, conn_id: str, queue: asyncio.Queue,
    token: str,
) -> None:
    wb_id: str = wb["id"]
    since_seq, thought = 0, None
    try:
        msg = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        if isinstance(msg, dict) and msg.get("type") == "subscribe":
            since_seq = int(msg.get("since_seq", 0))
            if "role" in msg:  # what the page believes it may do
                thought = (msg.get("role"), bool(msg.get("can_use_agent")))
    except (asyncio.TimeoutError, ValueError, TypeError):
        pass

    async with open_db() as db:
        async with db.execute(
            "SELECT * FROM events WHERE whiteboard_id = %s AND seq > %s ORDER BY seq ASC", (wb_id, since_seq)
        ) as cur:
            missed = await cur.fetchall()
    replayed = since_seq
    for ev in missed:
        replayed = ev["seq"]
        await websocket.send_json({
            "type": "event",
            "event": {
                "seq": ev["seq"], "id": ev["id"], "ts": ev["ts"],
                "client_id": ev["client_id"], "type": ev["type"],
                "payload": json.loads(ev["payload"]),
            },
        })
    # The page asked what it may do a moment ago; if that has changed since, say so
    if thought is not None and thought != (wb["role"], wb["can_use_agent"]):
        await websocket.send_json({"type": "access", "role": wb["role"], "can_use_agent": wb["can_use_agent"]})

    async def _save(raw: Any) -> None:
        try:
            batch = EventsBatchIn(events=raw)
            async with open_db() as db:
                wb = await get_whiteboard(wb_id, db, user_id, need="editor")
                await append_events(wb_id, user_id, await check_events(batch.events, wb, user_id, db), db)
        except (ValidationError, psycopg.DataError):
            await queue.put({"type": "error", "error": {"code": "INVALID_REQUEST", "message": "Invalid events."}})
        except HTTPException as exc:
            await queue.put({"type": "error", "error": exc.detail})

    async def _receiver() -> None:
        while True:
            try:
                msg = await websocket.receive_json()
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "cursor.move":
                x, y = msg.get("x"), msg.get("y")
                if all(isinstance(v, (int, float)) and math.isfinite(v) for v in (x, y)):
                    await pubsub.publish(wb_id, {
                        "type": "cursor.move", "client_id": user_id, "name": username, "conn": conn_id, "x": x, "y": y,
                    })
            elif msg.get("type") == "events" and msg.get("events"):
                await _save(msg["events"])

    async def _sender() -> None:
        access = wb["role"], wb["can_use_agent"]
        while True:
            item = await queue.get()
            if item["type"] == ACCESS_CHANGED:
                if await _signed_out(websocket, token):
                    return
                now = await _find_board(wb_id, user_id)
                if not now:
                    await _close_gone(websocket, token)
                    return
                if access != (now["role"], now["can_use_agent"]):
                    access = now["role"], now["can_use_agent"]
                    await websocket.send_json({"type": "access", "role": access[0], "can_use_agent": access[1]})
            elif item["type"] == "event" and item["event"]["seq"] <= replayed:
                continue
            elif item.get("conn") != conn_id:  # not our own cursor
                await websocket.send_json(item)

    async def _pinger() -> None:
        while True:
            await asyncio.sleep(_PING_INTERVAL)
            await queue.put({"type": "ping"})

    tasks = [asyncio.create_task(job()) for job in (_receiver, _sender, _pinger)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
