import base64
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError

from ..auth import get_current_client
from ..database import Db, WithDb
from ..db_helpers import get_whiteboard
from ..errors import bad_request, conflict, forbidden, unprocessable
from ..locks import get_write_lock
from ..models import (
    ElementOut,
    EventAccepted,
    EventIn,
    EventOut,
    EventsBatchIn,
    EventsBatchOut,
    EventsListOut,
    EventType,
    SnapshotOut,
    WhiteboardUpdate,
)
from ..pubsub import ACCESS_CHANGED, pubsub

router = APIRouter(prefix="/whiteboards", tags=["events"])

# Author of what the agent draws; its events name the person who asked as created_by
AI_CLIENT_ID = "ai-artist"
# cursor.move is never stored
_EPHEMERAL: set[str] = {EventType.cursor_move.value}
# these events don't affect the snapshot's element list
_SNAPSHOT_SKIP: set[str] = {
    EventType.canvas_pan.value,
    EventType.canvas_resize.value,
    EventType.whiteboard_update.value,
}


# ---------- Cursor helpers ----------

def _encode_cursor(seq: int) -> str:
    return base64.urlsafe_b64encode(f"seq:{seq}".encode()).decode()


def _decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        return int(raw.split(":", 1)[1])
    except Exception:
        raise bad_request("Invalid cursor value.")


# ---------- Snapshot computation ----------

def _creator(client_id: str, payload: dict[str, Any]) -> Optional[str]:
    by = payload.get("created_by") if client_id == AI_CLIENT_ID else client_id  # nobody else may claim a name
    return by if isinstance(by, str) else None


def _apply_events(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Replay events into a dict of element_id → element state."""
    elements: dict[str, dict[str, Any]] = {}

    for ev in events:
        etype = ev["type"]
        p = ev["payload"]
        ts = ev["ts"]

        if etype == "element.create":
            eid = p.get("element_id")
            if not eid:
                continue
            elements[eid] = {
                "element_id": eid,
                # Restoring or replacing something does not make it yours
                "created_by": elements[eid]["created_by"] if eid in elements else _creator(ev["client_id"], p),
                "type": p.get("type", "stroke"),
                "created_at": ts,
                "updated_at": ts,
                "deleted": False,
                "z_index": p.get("z_index", 0),
                "data": p.get("data", {}),
            }

        elif etype == "element.update":
            eid = p.get("element_id")
            if not eid or eid not in elements:
                continue
            el = elements[eid]
            el["updated_at"] = ts
            if "z_index" in p:
                el["z_index"] = p["z_index"]
            if "data" in p:
                el["data"] = {**el["data"], **p["data"]}

        elif etype == "element.delete":
            eids: list[str] = p.get("element_ids") or (
                [p["element_id"]] if p.get("element_id") else []
            )
            for eid in eids:
                if eid in elements:
                    elements[eid]["deleted"] = True
                    elements[eid]["updated_at"] = ts

        elif etype == "element.move":
            eids = p.get("element_ids", [])
            dx, dy = float(p.get("dx", 0)), float(p.get("dy", 0))
            for eid in eids:
                if eid not in elements:
                    continue
                d = elements[eid]["data"]
                if "points" in d:
                    d["points"] = [[pt[0] + dx, pt[1] + dy] for pt in d["points"]]
                else:
                    d["x"] = d.get("x", 0) + dx
                    d["y"] = d.get("y", 0) + dy
                elements[eid]["updated_at"] = ts

        elif etype == "element.reorder":
            for change in p.get("changes", []):
                eid = change.get("element_id")
                if eid and eid in elements:
                    elements[eid]["z_index"] = change.get("z_index", elements[eid]["z_index"])
                    elements[eid]["updated_at"] = ts

    return elements


async def load_elements(
    wb_id: str, db: Db
) -> tuple[dict[str, dict[str, Any]], int]:
    """Return (element_id → element state, latest seq) for a board."""
    async with db.execute(
        "SELECT seq, type, payload, ts, client_id FROM events"
        " WHERE whiteboard_id = %s AND type <> ALL(%s) ORDER BY seq ASC",
        (wb_id, list(_SNAPSHOT_SKIP | _EPHEMERAL)),
    ) as cur:
        rows = await cur.fetchall()

    ev_dicts = [{"type": r["type"], "payload": json.loads(r["payload"]), "ts": r["ts"], "client_id": r["client_id"]}
                for r in rows]
    return _apply_events(ev_dicts), max((r["seq"] for r in rows), default=0)


def _json_start(element_id: str) -> str:
    """An id as json.dumps writes it, up to the first quote."""
    return json.dumps(element_id)[1:].split('"', 1)[0]


async def _check_deletes(events: list[EventIn], wb_id: str, client_id: str, db: Db) -> None:
    """Refuse to delete what someone else made."""
    ids: set[str] = set()
    for ev in events:
        if ev.type == EventType.element_delete:
            named = ev.payload.get("element_ids") or [ev.payload.get("element_id")]
            if not isinstance(named, list) or not all(isinstance(i, str) for i in named):
                raise unprocessable("Invalid element.delete event.")
            ids.update(named)
    if not ids:
        return
    # The payload is not read as JSON in SQL: PostgreSQL refuses some that we store, such as with
    # \u0000 in it. Instead find where an id is written like one of these, up to its first quote,
    # which may bring a few rows too many. Then compare here.
    starts = list({_json_start(i) for i in ids})
    async with db.execute(
        "SELECT client_id, payload FROM events WHERE whiteboard_id = %s AND type = 'element.create' AND EXISTS"
        " (SELECT 1 FROM unnest(string_to_array(payload, '\"element_id\": \"')) part WHERE split_part(part, '\"', 1) = ANY(%s))"
        " ORDER BY seq",
        (wb_id, starts),
    ) as cur:
        rows = await cur.fetchall()
    creators: dict[str, Optional[str]] = {}
    for row in rows:
        payload = json.loads(row["payload"])
        eid = payload.get("element_id")
        if isinstance(eid, str) and eid in ids:
            creators.setdefault(eid, _creator(row["client_id"], payload))
    if any(by != client_id for by in creators.values()):
        raise forbidden("Only the owner of the board can delete other people's work.")


async def check_events(
    events: list[EventIn], wb: dict[str, Any], client_id: str, db: Db
) -> list[EventIn]:
    """Return the events that can be stored, refusing any the client may not make."""
    storable = [ev for ev in events if ev.type.value not in _EPHEMERAL]
    if not storable:
        raise unprocessable("No storable events. cursor.move must be sent over WebSocket.")
    for ev in storable:
        if ev.type == EventType.whiteboard_update:
            if wb["owner_id"] != client_id:
                raise forbidden("Only the owner can change the title or sharing of this whiteboard.")
            try:
                update = WhiteboardUpdate.model_validate(ev.payload)
            except ValidationError:
                raise unprocessable("Invalid whiteboard.update event.")
            ev.payload = update.model_dump(mode="json", exclude_none=True, exclude={"slug", "link_role"})
    if wb["role"] != "owner":
        await _check_deletes(storable, wb["id"], client_id, db)
    return storable


async def append_events(
    wb_id: str, client_id: str, events: list[EventIn], db: Db
) -> list[EventAccepted]:
    """Store events under the board's write lock, then broadcast them."""
    now = datetime.now(timezone.utc).isoformat()
    accepted: list[EventAccepted] = []
    broadcast: list[dict[str, Any]] = []

    await db.release()  # wait for the lock without a connection, which whoever has the lock may need
    async with get_write_lock(wb_id):
        async with db.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE whiteboard_id = %s", (wb_id,)
        ) as cur:
            seq: int = (await cur.fetchone())[0]

        known: dict[str, int] = {}  # ids already stored, from an earlier attempt
        ids = [ev.id for ev in events if ev.id]
        if ids:
            async with db.execute(
                "SELECT id, seq, whiteboard_id, client_id FROM events WHERE id = ANY(%s)", (ids,)
            ) as cur:
                async for row in cur:
                    if row["whiteboard_id"] != wb_id or row["client_id"] != client_id:
                        raise conflict("An event id is already in use.")
                    known[row["id"]] = row["seq"]

        for ev in events:
            evt_id = ev.id or "evt_" + uuid.uuid4().hex
            client_event_id: Optional[str] = ev.payload.get("element_id")
            if evt_id in known:
                accepted.append(EventAccepted(seq=known[evt_id], id=evt_id, client_event_id=client_event_id))
                continue
            seq += 1
            known[evt_id] = seq
            await db.execute(
                "INSERT INTO events (id, whiteboard_id, seq, ts, client_id, type, payload)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (evt_id, wb_id, seq, now, client_id, ev.type.value, json.dumps(ev.payload)),
            )
            accepted.append(EventAccepted(seq=seq, id=evt_id, client_event_id=client_event_id))
            broadcast.append({
                "seq": seq, "id": evt_id, "ts": now,
                "client_id": client_id, "type": ev.type.value, "payload": ev.payload,
            })

            if ev.type == EventType.whiteboard_update:
                p = ev.payload
                wb_cols: dict[str, Any] = {}
                if "title" in p:
                    wb_cols["title"] = p["title"]
                if "visibility" in p:
                    wb_cols["visibility"] = p["visibility"]
                if "metadata" in p:
                    wb_cols["metadata"] = json.dumps(p["metadata"])
                if wb_cols:
                    set_clause = ", ".join(f"{k} = %s" for k in wb_cols)
                    await db.execute(
                        f"UPDATE whiteboards SET {set_clause} WHERE id = %s",
                        [*wb_cols.values(), wb_id],
                    )

        await db.execute("UPDATE whiteboards SET updated_at = %s WHERE id = %s", (now, wb_id))
        await db.commit()

    for msg in broadcast:
        await pubsub.publish(wb_id, {"type": "event", "event": msg})
        if msg["type"] == EventType.whiteboard_update.value and "visibility" in msg["payload"]:
            await pubsub.publish(wb_id, {"type": ACCESS_CHANGED})

    return accepted


# ---------- Routes ----------

@router.get("/{id_or_slug}/snapshot", response_model=SnapshotOut)
async def get_snapshot(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> SnapshotOut:
    wb = await get_whiteboard(id_or_slug, db, client_id)
    wb_id: str = wb["id"]

    elements_map, max_seq = await load_elements(wb_id, db)

    return SnapshotOut(
        whiteboard_id=wb_id,
        seq=max_seq,
        snapshot_at=datetime.now(timezone.utc).isoformat(),
        elements=[ElementOut(**el) for el in elements_map.values()],
    )


@router.get("/{id_or_slug}/events", response_model=EventsListOut)
async def list_events(
    id_or_slug: str,
    since_seq: Optional[int] = Query(default=None),
    since: Optional[str] = Query(default=None),
    until_seq: Optional[int] = Query(default=None),
    until: Optional[str] = Query(default=None),
    types: Optional[str] = Query(default=None),
    client_id_filter: Optional[str] = Query(default=None, alias="client_id"),
    limit: int = Query(default=100, ge=1, le=1000),
    cursor: Optional[str] = Query(default=None),
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> EventsListOut:
    wb = await get_whiteboard(id_or_slug, db, client_id)
    wb_id: str = wb["id"]

    conds = ["whiteboard_id = %s"]
    params: list[Any] = [wb_id]

    effective_since = _decode_cursor(cursor) if cursor else since_seq
    if effective_since is not None:
        conds.append("seq > %s")
        params.append(effective_since)
    elif since is not None:
        conds.append("ts >= %s")
        params.append(since)

    if until_seq is not None:
        conds.append("seq <= %s")
        params.append(until_seq)
    elif until is not None:
        conds.append("ts <= %s")
        params.append(until)

    if types:
        type_list = [t.strip() for t in types.split(",")]
        conds.append("type = ANY(%s)")
        params.append(type_list)

    if client_id_filter:
        conds.append("client_id = %s")
        params.append(client_id_filter)

    where = " AND ".join(conds)
    params.append(limit + 1)

    async with db.execute(
        f"SELECT * FROM events WHERE {where} ORDER BY seq ASC LIMIT %s", params
    ) as cur:
        rows = await cur.fetchall()

    has_more = len(rows) > limit
    rows = rows[:limit]

    events_out = [
        EventOut(
            seq=r["seq"], id=r["id"], ts=r["ts"],
            client_id=r["client_id"], type=r["type"],
            payload=json.loads(r["payload"]),
        )
        for r in rows
    ]

    next_cursor = _encode_cursor(rows[-1]["seq"]) if has_more and rows else None
    return EventsListOut(
        whiteboard_id=wb_id, events=events_out, next_cursor=next_cursor, has_more=has_more
    )


@router.post("/{id_or_slug}/events", status_code=201, response_model=EventsBatchOut)
async def post_events(
    id_or_slug: str,
    body: EventsBatchIn,
    client_id: str = Depends(get_current_client),
    db: Db = WithDb,
) -> EventsBatchOut:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="editor")
    wb_id: str = wb["id"]

    storable = await check_events(body.events, wb, client_id, db)
    return EventsBatchOut(accepted=await append_events(wb_id, client_id, storable, db))
