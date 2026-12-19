import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

import aiosqlite
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from ..auth import _decode as decode_token
from ..config import DATABASE_PATH
from ..db_helpers import get_whiteboard
from ..locks import get_write_lock
from ..pubsub import pubsub
from ..routers.events import _EPHEMERAL

router = APIRouter(tags=["websocket"])

_PING_INTERVAL = 30  # seconds


@router.websocket("/whiteboards/{id_or_slug}/ws")
async def whiteboard_ws(
    websocket: WebSocket,
    id_or_slug: str,
    token: Optional[str] = Query(default=None),
) -> None:
    if not token:
        await websocket.close(code=4001, reason="token required")
        return
    try:
        payload = decode_token(token)
        client_id: str = payload["sub"]
    except Exception:
        await websocket.close(code=4001, reason="invalid token")
        return

    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        try:
            wb = await get_whiteboard(id_or_slug, db, client_id)  # also enforces visibility
        except HTTPException:
            wb = None

    if not wb:
        await websocket.close(code=4004, reason="whiteboard not found")
        return

    wb_id: str = wb["id"]
    await websocket.accept()

    # Expect subscribe handshake
    since_seq = 0
    try:
        msg = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        if isinstance(msg, dict) and msg.get("type") == "subscribe":
            since_seq = int(msg.get("since_seq", 0))
    except (asyncio.TimeoutError, Exception):
        pass

    # Replay missed events
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM events WHERE whiteboard_id = ? AND seq > ? ORDER BY seq ASC",
            (wb_id, since_seq),
        ) as cur:
            missed = await cur.fetchall()

    for ev in missed:
        try:
            await websocket.send_json({
                "type": "event",
                "event": {
                    "seq": ev["seq"], "id": ev["id"], "ts": ev["ts"],
                    "client_id": ev["client_id"], "type": ev["type"],
                    "payload": json.loads(ev["payload"]),
                },
            })
        except Exception:
            return

    q_sub = pubsub.subscribe(wb_id)

    async def _receiver() -> None:
        try:
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                msg_type = msg.get("type")

                if msg_type == "pong":
                    pass

                elif msg_type == "cursor.move":
                    await pubsub.publish(wb_id, {
                        "type": "cursor.move",
                        "client_id": client_id,
                        "x": msg.get("x", 0),
                        "y": msg.get("y", 0),
                    })

                elif msg_type == "events":
                    raw_events = msg.get("events") or []
                    if not raw_events:
                        continue
                    now = datetime.now(timezone.utc).isoformat()
                    storable = [e for e in raw_events if e.get("type") not in _EPHEMERAL]
                    if not storable:
                        continue

                    broadcast_batch = []
                    async with aiosqlite.connect(DATABASE_PATH) as wdb:
                        wdb.row_factory = aiosqlite.Row
                        async with get_write_lock(wb_id):
                            async with wdb.execute(
                                "SELECT COALESCE(MAX(seq), 0) FROM events WHERE whiteboard_id = ?",
                                (wb_id,),
                            ) as cur:
                                base_seq: int = (await cur.fetchone())[0]

                            for i, ev_data in enumerate(storable):
                                seq = base_seq + i + 1
                                evt_id = "evt_" + uuid.uuid4().hex
                                ev_type = ev_data.get("type", "")
                                ev_payload = ev_data.get("payload", {})
                                await wdb.execute(
                                    "INSERT INTO events (id, whiteboard_id, seq, ts, client_id, type, payload)"
                                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (evt_id, wb_id, seq, now, client_id, ev_type, json.dumps(ev_payload)),
                                )
                                broadcast_batch.append({
                                    "seq": seq, "id": evt_id, "ts": now,
                                    "client_id": client_id, "type": ev_type, "payload": ev_payload,
                                })

                            await wdb.execute(
                                "UPDATE whiteboards SET updated_at = ? WHERE id = ?", (now, wb_id)
                            )
                            await wdb.commit()

                    for item in broadcast_batch:
                        await pubsub.publish(wb_id, {"type": "event", "event": item})

        except (WebSocketDisconnect, RuntimeError):
            pass

    async def _sender() -> None:
        try:
            while True:
                item = await q_sub.get()
                await websocket.send_json(item)
        except (WebSocketDisconnect, RuntimeError):
            pass

    async def _pinger() -> None:
        try:
            while True:
                await asyncio.sleep(_PING_INTERVAL)
                await websocket.send_json({"type": "ping"})
        except (WebSocketDisconnect, RuntimeError):
            pass

    tasks = [
        asyncio.create_task(_receiver()),
        asyncio.create_task(_sender()),
        asyncio.create_task(_pinger()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        pubsub.unsubscribe(wb_id, q_sub)
