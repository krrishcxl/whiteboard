"""People given a role on a board by name. Only the board's owner can see or change them."""
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Depends

from ..auth import find_user, get_current_client, lookups
from ..database import get_db
from ..db_helpers import get_whiteboard
from ..errors import bad_request, not_found
from ..models import MemberIn, MemberOut
from ..pubsub import ACCESS_CHANGED, pubsub

router = APIRouter(prefix="/whiteboards", tags=["members"])

_MAX_MEMBERS = 200


async def _find(name: str, client_id: str, db: aiosqlite.Connection) -> tuple[str, str]:
    """Return (id, username) of the account with this username or sign-in email."""
    lookups.check(client_id)
    row = await find_user(name, db)
    if row:
        return row["id"], row["username"]
    async with db.execute(
        "SELECT DISTINCT users.id, users.username FROM identities JOIN users ON users.id = user_id WHERE lower(email) = ?",
        (name.strip().lower(),),
    ) as cur:
        rows = await cur.fetchall()
    if len(rows) != 1:
        lookups.add(client_id)  # so that names cannot be guessed in bulk
        raise not_found("An account with that name or email was")
    return rows[0]["id"], rows[0]["username"]


@router.get("/{id_or_slug}/members", response_model=list[MemberOut])
async def list_members(
    id_or_slug: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> list[MemberOut]:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="owner")
    async with db.execute(
        "SELECT m.*, u.username FROM members m JOIN users u ON u.id = m.user_id WHERE whiteboard_id = ? ORDER BY u.username",
        (wb["id"],),
    ) as cur:
        return [MemberOut(**{k: r[k] for k in MemberOut.model_fields}) for r in await cur.fetchall()]


@router.put("/{id_or_slug}/members", response_model=MemberOut)
async def set_member(
    id_or_slug: str,
    body: MemberIn,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> MemberOut:
    """Give someone a role, or change the one they have."""
    wb = await get_whiteboard(id_or_slug, db, client_id, need="owner")
    user_id, username = await _find(body.user, client_id, db)
    if user_id == wb["owner_id"]:
        raise bad_request("You own this board, so you can already do everything.")
    async with db.execute(
        "SELECT COUNT(*) FROM members WHERE whiteboard_id = ? AND user_id != ?", (wb["id"], user_id)
    ) as cur:
        if (await cur.fetchone())[0] >= _MAX_MEMBERS:
            raise bad_request(f"A board can have up to {_MAX_MEMBERS} people added by name.")
    agent = body.can_use_agent and body.role == "editor"
    await db.execute(
        "INSERT INTO members (whiteboard_id, user_id, role, can_use_agent, added_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (whiteboard_id, user_id) DO UPDATE SET role = excluded.role, can_use_agent = excluded.can_use_agent",
        (wb["id"], user_id, body.role, agent, datetime.now(timezone.utc).isoformat()),
    )
    await db.commit()
    await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})
    return MemberOut(user_id=user_id, username=username, role=body.role, can_use_agent=agent)


@router.delete("/{id_or_slug}/members/{user_id}", status_code=204)
async def remove_member(
    id_or_slug: str,
    user_id: str,
    client_id: str = Depends(get_current_client),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    wb = await get_whiteboard(id_or_slug, db, client_id, need="owner")
    await db.execute("DELETE FROM members WHERE whiteboard_id = ? AND user_id = ?", (wb["id"], user_id))
    await db.commit()
    await pubsub.publish(wb["id"], {"type": ACCESS_CHANGED})
