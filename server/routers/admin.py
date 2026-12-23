"""Site admins: manage every account and board. Each change is recorded in the admin log."""
import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import aiosqlite
from fastapi import APIRouter, Depends, Query

from ..auth import User, find_user, require_admin
from ..database import get_db
from ..db_helpers import log_admin
from ..errors import bad_request, not_found
from ..models import AdminAIOut, AdminAIUpdate, AdminBoardOut, AdminBoardUpdate, AdminLogOut, AdminPage, AdminUserOut, AdminUserUpdate
from .. import settings
from ..config import AI_KEY_CHECK
from ..plans import current_plan, site_spend
from ..pubsub import ACCESS_CHANGED, pubsub

router = APIRouter(prefix="/admin", tags=["admin"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _like(q: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", q.strip().lower()) + "%"


def _page(data: list[Any], total: int, page: int, per_page: int) -> AdminPage:
    return AdminPage(data=data, pagination={
        "page": page, "per_page": per_page, "total": total, "total_pages": max(1, (total + per_page - 1) // per_page),
    })


_USER_COLUMNS = (
    "u.id, u.username, u.created_at, u.is_admin, u.disabled_at, u.can_use_ai, u.password_hash != '' AS has_password,"
    " u.plan, u.plan_until, (SELECT chats FROM ai_usage a WHERE a.user_id = u.id AND a.month = strftime('%Y-%m', 'now')) AS ai_chats,"
    " (SELECT COUNT(*) FROM whiteboards w WHERE w.owner_id = u.id AND w.deleted_at IS NULL) AS boards,"
    " (SELECT group_concat(email, ' ') FROM identities i WHERE i.user_id = u.id AND email IS NOT NULL) AS emails"
)


def _user_out(r: aiosqlite.Row) -> AdminUserOut:
    return AdminUserOut(
        id=r["id"], username=r["username"], emails=sorted(set((r["emails"] or "").split())),
        has_password=bool(r["has_password"]), is_admin=bool(r["is_admin"]), disabled=bool(r["disabled_at"]),
        can_use_ai=bool(r["can_use_ai"]), created_at=r["created_at"], boards=r["boards"],
        plan=(plan := current_plan(r["plan"], r["plan_until"])), plan_until=r["plan_until"] if plan != "free" else None,
        ai_chats=r["ai_chats"] or 0,
    )


async def _user(user_id: str, db: aiosqlite.Connection) -> aiosqlite.Row:
    async with db.execute(f"SELECT {_USER_COLUMNS} FROM users u WHERE u.id = ?", (user_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise not_found("Account")
    return row


async def _other_active_admins(user_id: str, db: aiosqlite.Connection) -> int:
    async with db.execute(
        "SELECT COUNT(*) FROM users WHERE is_admin = 1 AND disabled_at IS NULL AND id != ?", (user_id,)
    ) as cur:
        return (await cur.fetchone())[0]


async def _board(board_id: str, db: aiosqlite.Connection) -> aiosqlite.Row:
    async with db.execute("SELECT * FROM whiteboards WHERE id = ?", (board_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise not_found("Whiteboard")
    return row


# ---------- People ----------

@router.get("/users", response_model=AdminPage)
async def list_users(
    q: str = Query(default="", max_length=200, description="Part of a username or sign-in email"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminPage:
    where, params = "1", {"limit": per_page, "offset": (page - 1) * per_page}
    if q.strip():
        where = (r"(u.username LIKE :q ESCAPE '\' OR EXISTS (SELECT 1 FROM identities i"
                 r" WHERE i.user_id = u.id AND lower(i.email) LIKE :q ESCAPE '\'))")
        params["q"] = _like(q)
    async with db.execute(f"SELECT COUNT(*) FROM users u WHERE {where}", params) as cur:
        total = (await cur.fetchone())[0]
    async with db.execute(
        f"SELECT {_USER_COLUMNS} FROM users u WHERE {where} ORDER BY u.created_at DESC, u.id LIMIT :limit OFFSET :offset",
        params,
    ) as cur:
        rows = await cur.fetchall()
    return _page([_user_out(r) for r in rows], total, page, per_page)


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: str,
    body: AdminUserUpdate,
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminUserOut:
    """Make someone a site admin or not, let them use the AI chat or not, and turn their account off or on."""
    row = await _user(user_id, db)
    removing = body.is_admin is False and row["is_admin"]
    disabling = body.disabled is True and not row["disabled_at"]
    if user_id == admin.id and (removing or disabling):
        raise bad_request("You cannot remove your own admin rights or turn off your own account.")
    if (removing or (disabling and row["is_admin"])) and not await _other_active_admins(user_id, db):
        raise bad_request("There must always be at least one site admin.")

    log = lambda action: log_admin(db, admin.id, admin.username, action, "user", user_id, row["username"])  # noqa: E731
    if body.is_admin is not None and body.is_admin != bool(row["is_admin"]):
        await db.execute("UPDATE users SET is_admin = ? WHERE id = ?", (int(body.is_admin), user_id))
        await log("user.admin" if body.is_admin else "user.unadmin")
    if body.disabled is not None and body.disabled != bool(row["disabled_at"]):
        if body.disabled:  # also ends every session
            await db.execute("UPDATE users SET disabled_at = ?, token_version = token_version + 1 WHERE id = ?", (_now(), user_id))
        else:
            await db.execute("UPDATE users SET disabled_at = NULL WHERE id = ?", (user_id,))
        await log("user.disable" if body.disabled else "user.enable")
    if body.can_use_ai is not None and body.can_use_ai != bool(row["can_use_ai"]):
        await db.execute(  # removing it also stops a newly linked Google account bringing it back
            "UPDATE users SET can_use_ai = ?, ai_blocked = ? WHERE id = ?", (int(body.can_use_ai), int(not body.can_use_ai), user_id)
        )
        await log("user.ai_on" if body.can_use_ai else "user.ai_off")
    if body.plan is not None:
        until = None
        if body.plan != "free" and body.plan_until:
            try:  # to the end of that day
                until = datetime.fromisoformat(body.plan_until[:10]).replace(hour=23, minute=59, tzinfo=timezone.utc).isoformat()
            except ValueError:
                raise bad_request("plan_until must be a date, such as 2027-06-30.")
        # A plan set here replaces any Stripe subscription's hold on the account until Stripe next reports it
        await db.execute(
            "UPDATE users SET plan = ?, plan_until = ?, stripe_subscription = NULL WHERE id = ?", (body.plan, until, user_id)
        )
        await log_admin(db, admin.id, admin.username, "user.plan", "user", user_id, row["username"],
                        f"{body.plan} until {until[:10]}" if until else body.plan)
    await db.commit()
    await pubsub.publish_all({"type": ACCESS_CHANGED})  # open boards recheck what this person may do
    return _user_out(await _user(user_id, db))


# ---------- AI settings ----------

def _tail(key: str) -> Optional[str]:
    return "…" + key[-4:] if key else None


async def _ai_out(db: aiosqlite.Connection) -> AdminAIOut:
    pin, pout = settings.prices()
    return AdminAIOut(
        enabled=settings.chat_enabled(), ready=settings.chat_ready(), model=settings.model(),
        openai_key=_tail(settings.key("openai")), openai_key_from=settings.key_source("openai"),
        anthropic_key=_tail(settings.key("anthropic")), anthropic_key_from=settings.key_source("anthropic"),
        budget=settings.budget(), price_in=pin, price_out=pout, spend=round(await site_spend(db), 2),
    )


async def check_key(which: str, key: str) -> None:
    """Ask the provider to list its models with the key. Raises a bad request if it is refused."""
    import httpx

    url, headers = (
        ("https://api.anthropic.com/v1/models", {"x-api-key": key, "anthropic-version": "2023-06-01"})
        if which == "anthropic" else
        ("https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"})
    )
    name = "Anthropic" if which == "anthropic" else "OpenAI"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise bad_request(f"Could not reach {name} to check the key ({type(exc).__name__}). Nothing was saved.")
    if res.status_code in (401, 403):
        raise bad_request(f"{name} did not accept that key. Nothing was saved.")
    if res.status_code >= 400:
        raise bad_request(f"{name} answered {res.status_code} when checking the key. Nothing was saved.")


@router.get("/ai", response_model=AdminAIOut)
async def get_ai(_: User = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)) -> AdminAIOut:
    """The AI chat's settings. Keys show only their last 4 characters."""
    return await _ai_out(db)


@router.put("/ai", response_model=AdminAIOut)
async def update_ai(
    body: AdminAIUpdate, admin: User = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db),
) -> AdminAIOut:
    """Change the AI chat's settings. A new key is checked with its provider first; "" removes one set here."""
    changes: dict[str, Any] = {}
    said: list[str] = []
    if body.enabled is not None and body.enabled != settings.chat_enabled():
        changes["ai_enabled"] = body.enabled
        said.append("chat on" if body.enabled else "chat off")
    if body.model is not None and body.model.strip() and body.model.strip() != settings.model():
        changes["model"] = body.model.strip()
        said.append(f"model {changes['model']}")
    for which in ("openai", "anthropic"):
        new = getattr(body, f"{which}_key")
        if new is None:
            continue
        new = new.strip()
        if not new:
            if settings.key_source(which) == "site":
                changes[f"{which}_key"] = None
                said.append(f"{which} key removed")
            continue
        if AI_KEY_CHECK:
            await check_key(which, new)
        changes[f"{which}_key"] = new
        said.append(f"{which} key {_tail(new)}")
    for field, label in (("budget", "budget $"), ("price_in", "price in $"), ("price_out", "price out $")):
        value = getattr(body, field)
        if value is not None:
            current = settings.budget() if field == "budget" else settings.prices()[field == "price_out"]
            if value != current:
                changes[field] = value
                said.append(f"{label}{value:g}")
    if changes:
        settings.save(changes)
        await log_admin(db, admin.id, admin.username, "settings.ai", "site", "ai", "AI chat", ", ".join(said))
        await db.commit()
    return await _ai_out(db)


@router.post("/users/{user_id}/sign-out", status_code=204)
async def sign_out_user(
    user_id: str,
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    """End every session of an account, including boards it has open."""
    row = await _user(user_id, db)
    await db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (user_id,))
    await log_admin(db, admin.id, admin.username, "user.sign_out", "user", user_id, row["username"])
    await db.commit()
    await pubsub.publish_all({"type": ACCESS_CHANGED})


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str,
    boards: Literal["transfer", "delete"] = Query(description="Give the account's boards to you, or delete them"),
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict[str, int]:
    """Delete an account. Deleted boards go to you too, so an admin can restore them."""
    row = await _user(user_id, db)
    if user_id == admin.id:
        raise bad_request("You cannot delete your own account here.")
    async with db.execute("SELECT id FROM whiteboards WHERE owner_id = ?", (user_id,)) as cur:
        owned = [r["id"] for r in await cur.fetchall()]
    async with db.execute(
        "SELECT COUNT(*) FROM whiteboards WHERE owner_id = ? AND deleted_at IS NULL", (user_id,)
    ) as cur:
        live = (await cur.fetchone())[0]
    if boards == "delete":
        await db.execute("UPDATE whiteboards SET deleted_at = ? WHERE owner_id = ? AND deleted_at IS NULL", (_now(), user_id))
    await db.execute("UPDATE whiteboards SET owner_id = ? WHERE owner_id = ?", (admin.id, user_id))
    if owned:  # an owner is not also a member
        await db.execute(
            f"DELETE FROM members WHERE user_id = ? AND whiteboard_id IN ({','.join('?' * len(owned))})", (admin.id, *owned)
        )
    for table in ("members", "identities", "visits"):
        await db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    await db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    detail = f"{live} boards " + ("given to " + admin.username if boards == "transfer" else "deleted")
    await log_admin(db, admin.id, admin.username, "user.delete", "user", user_id, row["username"], detail)
    await db.commit()
    await pubsub.publish_all({"type": ACCESS_CHANGED})
    return {"boards": live}


# ---------- Boards ----------

@router.get("/boards", response_model=AdminPage)
async def list_boards(
    q: str = Query(default="", max_length=200, description="Part of a title or owner's username, or a whole link name or id"),
    status: Literal["active", "deleted"] = "active",
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminPage:
    where = "w.deleted_at IS NULL" if status == "active" else "w.deleted_at IS NOT NULL"
    params: dict[str, Any] = {"limit": per_page, "offset": (page - 1) * per_page}
    if q.strip():
        # A link's name ends in random letters, so it matches only in full
        where += r" AND (lower(w.title) LIKE :q ESCAPE '\' OR u.username LIKE :q ESCAPE '\' OR w.slug = :exact OR w.id = :exact)"
        params.update(q=_like(q), exact=q.strip())
    joined = "FROM whiteboards w LEFT JOIN users u ON u.id = w.owner_id"
    async with db.execute(f"SELECT COUNT(*) {joined} WHERE {where}", params) as cur:
        total = (await cur.fetchone())[0]
    order = "w.updated_at" if status == "active" else "w.deleted_at"
    async with db.execute(
        "SELECT w.*, u.username AS owner_name,"
        " (SELECT COUNT(*) FROM members m WHERE m.whiteboard_id = w.id) AS people,"
        " (SELECT COALESCE(SUM(LENGTH(data)), 0) FROM images i WHERE i.whiteboard_id = w.id) AS image_bytes"
        f" {joined} WHERE {where} ORDER BY {order} DESC, w.id LIMIT :limit OFFSET :offset",
        params,
    ) as cur:
        rows = await cur.fetchall()
    return _page([AdminBoardOut(**{k: r[k] for k in AdminBoardOut.model_fields}) for r in rows], total, page, per_page)


async def _find_account(name: str, db: aiosqlite.Connection) -> aiosqlite.Row:
    row = await find_user(name, db)
    if row:
        return row
    async with db.execute(
        "SELECT DISTINCT users.* FROM identities JOIN users ON users.id = user_id WHERE lower(email) = ?",
        (name.strip().lower(),),
    ) as cur:
        rows = await cur.fetchall()
    if len(rows) != 1:
        raise not_found("An account with that name or email was")
    return rows[0]


@router.patch("/boards/{board_id}", response_model=AdminBoardOut)
async def change_owner(
    board_id: str,
    body: AdminBoardUpdate,
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminBoardOut:
    """Give a board to another account. The previous owner can still edit it."""
    board = await _board(board_id, db)
    new = await _find_account(body.owner, db)
    if new["id"] == board["owner_id"]:
        raise bad_request(f"{new['username']} already owns this board.")
    if new["disabled_at"]:
        raise bad_request(f"{new['username']}'s account is turned off.")
    old: Optional[str] = board["owner_id"]
    async with db.execute("SELECT username FROM users WHERE id = ?", (old,)) as cur:
        old_row = await cur.fetchone()
    await db.execute("UPDATE whiteboards SET owner_id = ? WHERE id = ?", (new["id"], board_id))
    await db.execute("DELETE FROM members WHERE whiteboard_id = ? AND user_id = ?", (board_id, new["id"]))
    if old_row:
        await db.execute(
            "INSERT INTO members (whiteboard_id, user_id, role, can_use_agent, added_at) VALUES (?, ?, 'editor', 0, ?)"
            " ON CONFLICT (whiteboard_id, user_id) DO UPDATE SET role = 'editor'",
            (board_id, old, _now()),
        )
    detail = f"from {old_row['username'] if old_row else 'nobody'} to {new['username']}"
    await log_admin(db, admin.id, admin.username, "board.owner", "board", board_id, board["title"], detail)
    await db.commit()
    await pubsub.publish(board_id, {"type": ACCESS_CHANGED})
    return await _board_out(board_id, db)


async def _board_out(board_id: str, db: aiosqlite.Connection) -> AdminBoardOut:
    async with db.execute(
        "SELECT w.*, u.username AS owner_name,"
        " (SELECT COUNT(*) FROM members m WHERE m.whiteboard_id = w.id) AS people,"
        " (SELECT COALESCE(SUM(LENGTH(data)), 0) FROM images i WHERE i.whiteboard_id = w.id) AS image_bytes"
        " FROM whiteboards w LEFT JOIN users u ON u.id = w.owner_id WHERE w.id = ?",
        (board_id,),
    ) as cur:
        r = await cur.fetchone()
    return AdminBoardOut(**{k: r[k] for k in AdminBoardOut.model_fields})


@router.delete("/boards/{board_id}", status_code=204)
async def delete_board(
    board_id: str,
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> None:
    """Delete a board. Admins can restore it."""
    board = await _board(board_id, db)
    if board["deleted_at"]:
        raise bad_request("That board is already deleted.")
    await db.execute("UPDATE whiteboards SET deleted_at = ? WHERE id = ?", (_now(), board_id))
    await log_admin(db, admin.id, admin.username, "board.delete", "board", board_id, board["title"])
    await db.commit()
    await pubsub.publish(board_id, {"type": ACCESS_CHANGED})


@router.post("/boards/{board_id}/restore", response_model=AdminBoardOut)
async def restore_board(
    board_id: str,
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminBoardOut:
    """Bring back a deleted board. One whose owner no longer exists becomes yours."""
    board = await _board(board_id, db)
    if not board["deleted_at"]:
        raise bad_request("That board is not deleted.")
    await db.execute(
        "UPDATE whiteboards SET deleted_at = NULL,"
        " owner_id = CASE WHEN owner_id IN (SELECT id FROM users) THEN owner_id ELSE ? END WHERE id = ?",
        (admin.id, board_id),
    )
    await log_admin(db, admin.id, admin.username, "board.restore", "board", board_id, board["title"])
    await db.commit()
    return await _board_out(board_id, db)


# ---------- Log ----------

@router.get("/log", response_model=AdminPage)
async def admin_log(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
) -> AdminPage:
    """What site admins have done, newest first."""
    async with db.execute("SELECT COUNT(*) FROM admin_log") as cur:
        total = (await cur.fetchone())[0]
    async with db.execute(
        "SELECT * FROM admin_log ORDER BY id DESC LIMIT ? OFFSET ?", (per_page, (page - 1) * per_page)
    ) as cur:
        rows = await cur.fetchall()
    return _page([AdminLogOut(**{k: r[k] for k in AdminLogOut.model_fields}) for r in rows], total, page, per_page)
