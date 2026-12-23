"""Plans, and the AI chat allowance that comes with each.

A chat is one message to the AI. Each plan limits how many chats an account has a
month, the tokens they may use in all, and how large one chat may be. Site admins
have no limit. Months are calendar months in UTC.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import aiosqlite

from . import settings

# Tokens are counted at about 3.5 characters each, the rate for the board's JSON
CHARS_PER_TOKEN = 3.5


@dataclass(frozen=True)
class Limits:
    chats: int       # a month
    tokens: int      # a month, in and out together
    max_in: int      # sent to the model in one chat: the board is trimmed to fit
    max_out: int     # the longest answer the model may write


PLANS: dict[str, Limits] = {
    "free": Limits(chats=30, tokens=150_000, max_in=8_000, max_out=4_000),
    "pro": Limits(chats=100, tokens=1_500_000, max_in=16_000, max_out=16_000),
    "team": Limits(chats=200, tokens=3_000_000, max_in=16_000, max_out=16_000),
}
# Site admins: still sized so one chat cannot run away
UNLIMITED = Limits(chats=0, tokens=0, max_in=24_000, max_out=32_000)

PLAN_NAMES = {"free": "Free", "pro": "Pro", "team": "Team"}


def month(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m")


def current_plan(plan: Optional[str], until: Optional[str], now: Optional[datetime] = None) -> str:
    """The plan in force: a paid plan past its end date is Free again."""
    if plan not in PLANS or plan == "free":
        return "free"
    if until:
        try:
            end = datetime.fromisoformat(until)
        except ValueError:
            return "free"
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if end <= (now or datetime.now(timezone.utc)):
            return "free"
    return plan


async def account(user_id: str, db: aiosqlite.Connection) -> dict:
    """The account's plan, limits and this month's use."""
    async with db.execute(
        "SELECT u.is_admin, u.plan, u.plan_until, u.plan_seats, u.stripe_customer, a.chats, a.tokens"
        " FROM users u LEFT JOIN ai_usage a ON a.user_id = u.id AND a.month = ? WHERE u.id = ?",
        (month(), user_id),
    ) as cur:
        r = await cur.fetchone()
    plan = current_plan(r[1], r[2]) if r else "free"
    unlimited = bool(r and r[0])
    return {
        "plan": plan,
        "plan_until": r[2] if r and plan != "free" else None,
        "seats": (r[3] or 1) if r else 1,
        "stripe_customer": r[4] if r else None,
        "unlimited": unlimited,
        "limits": UNLIMITED if unlimited else PLANS[plan],
        "chats": (r[5] or 0) if r else 0,
        "tokens": (r[6] or 0) if r else 0,
    }


async def reserve(user_id: str, limits: Limits, unlimited: bool, db: aiosqlite.Connection) -> bool:
    """Count one chat now, before the model is asked, unless the month's allowance is used up.

    Counting first means two chats sent at once cannot both slip under the limit.
    """
    m = month()
    if unlimited:
        await db.execute(
            "INSERT INTO ai_usage (user_id, month, chats, tokens) VALUES (?, ?, 1, 0)"
            " ON CONFLICT (user_id, month) DO UPDATE SET chats = chats + 1",
            (user_id, m),
        )
        await db.commit()
        return True
    cur = await db.execute(
        "INSERT INTO ai_usage (user_id, month, chats, tokens) VALUES (?, ?, 1, 0)"
        " ON CONFLICT (user_id, month) DO UPDATE SET chats = chats + 1"
        " WHERE ai_usage.chats < ? AND ai_usage.tokens < ?",
        (user_id, m, limits.chats, limits.tokens),
    )
    await db.commit()
    return cur.rowcount > 0


async def settle(user_id: str, used: Optional[tuple[int, int]], db: aiosqlite.Connection) -> None:
    """Add the tokens a chat used. With no answer from the model at all, give the chat back."""
    m = month()
    if used is None:
        await db.execute(
            "UPDATE ai_usage SET chats = MAX(chats - 1, 0) WHERE user_id = ? AND month = ?", (user_id, m)
        )
    else:
        tin, tout = max(0, used[0]), max(0, used[1])
        await db.execute(
            "UPDATE ai_usage SET tokens = tokens + ? WHERE user_id = ? AND month = ?", (tin + tout, user_id, m)
        )
        await db.execute(
            "INSERT INTO ai_spend (month, tokens_in, tokens_out) VALUES (?, ?, ?) ON CONFLICT (month)"
            " DO UPDATE SET tokens_in = tokens_in + excluded.tokens_in, tokens_out = tokens_out + excluded.tokens_out",
            (m, tin, tout),
        )
    await db.commit()


async def site_spend(db: aiosqlite.Connection) -> float:
    """What the whole site spent on AI this month, in US dollars, from the token counts and the model's prices."""
    async with db.execute("SELECT tokens_in, tokens_out FROM ai_spend WHERE month = ?", (month(),)) as cur:
        r = await cur.fetchone()
    pin, pout = settings.prices()
    return (r[0] * pin + r[1] * pout) / 1e6 if r else 0.0


async def paused(db: aiosqlite.Connection) -> bool:
    """True once this month's spending reaches the site's monthly AI budget."""
    limit = settings.budget()
    return limit > 0 and await site_spend(db) >= limit


def _next_month() -> str:
    now = datetime.now(timezone.utc)
    first = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1)
    return f"{first.day} {first.strftime('%B')}"


PAUSED_MESSAGE = "The AI chat is paused: this site has reached its AI spending limit for the month. It starts again on {}."


def limit_message(acct: dict) -> str:
    lim: Limits = acct["limits"]
    reset = _next_month()
    what = (f"all {lim.chats} AI chats" if acct["chats"] >= lim.chats
            else "this month's AI allowance")
    more = " Upgrade for more." if acct["plan"] != "team" else ""
    return f"You have used {what} on the {PLAN_NAMES[acct['plan']]} plan. It resets on {reset}.{more}"
