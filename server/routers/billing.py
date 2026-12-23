"""Plans: what an account has and has used, and Stripe's notifications about payments.

People pay through Stripe payment links. Each link carries the account's id as
client_reference_id, so when Stripe reports a finished checkout we know whose it is.
After that, subscription changes find the account by its Stripe customer.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode

import aiosqlite
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from .. import plans
from ..auth import User, get_current_user
from ..config import (
    AI_MONTHLY_BUDGET, STRIPE_LINKS, STRIPE_PORTAL_URL, STRIPE_PRO_PRODUCT, STRIPE_SECRET_KEY, STRIPE_TEAM_PRODUCT,
    STRIPE_WEBHOOK_SECRET,
)
from ..database import get_db
from ..db_helpers import log_admin
from ..models import BillingOut
from .draw import usage_out

router = APIRouter(prefix="/billing", tags=["billing"])

_TOLERANCE = 300          # seconds a notification's signature stays good
_GRACE = timedelta(days=3)  # a renewal payment may arrive a little after the period ends
_ACTIVE = {"active", "trialing", "past_due"}


@router.get("", response_model=BillingOut)
async def billing(user: User = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)) -> BillingOut:
    """The account's plan, this month's AI use, and where to upgrade or manage the plan."""
    acct = await plans.account(user.id, db)
    ref = urlencode({"client_reference_id": user.id})
    links = {k: f"{url}{'&' if '?' in url else '?'}{ref}" for k, url in STRIPE_LINKS.items()} if STRIPE_WEBHOOK_SECRET else {}
    return BillingOut(
        plan=acct["plan"], plan_until=acct["plan_until"], seats=acct["seats"], usage=usage_out(acct),
        links=links, portal_url=STRIPE_PORTAL_URL or None,
        site_spend=round(await plans.site_spend(db), 2) if user.is_admin else None,
        site_budget=AI_MONTHLY_BUDGET if user.is_admin else None,
    )


# ---------- Stripe ----------

def verify(payload: bytes, header: str, secret: str, now: Optional[float] = None) -> bool:
    """Check a Stripe-Signature header: an HMAC of "timestamp.body" with the endpoint's secret."""
    parts: dict[str, list[str]] = {}
    for item in header.split(","):
        key, _, value = item.strip().partition("=")
        parts.setdefault(key, []).append(value)
    try:
        stamp = int(parts["t"][0])
    except (KeyError, ValueError):
        return False
    if abs((now or time.time()) - stamp) > _TOLERANCE:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))


async def fetch_subscription(sub_id: str) -> Optional[dict[str, Any]]:
    """The subscription as Stripe has it now, so late or out-of-order notifications cannot undo newer ones."""
    if not STRIPE_SECRET_KEY:
        return None
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.get(f"https://api.stripe.com/v1/subscriptions/{sub_id}", auth=(STRIPE_SECRET_KEY, ""))
    if res.status_code != 200:
        raise RuntimeError(f"Stripe answered {res.status_code} for the subscription")
    return res.json()


def _plan_for(product: Any) -> Optional[str]:
    product = product.get("id") if isinstance(product, dict) else product
    return {STRIPE_PRO_PRODUCT: "pro", STRIPE_TEAM_PRODUCT: "team"}.get(product) if product else None


async def _account_for(field: str, value: Any, db: aiosqlite.Connection) -> Optional[aiosqlite.Row]:
    if not isinstance(value, str) or not value:
        return None
    async with db.execute(
        f"SELECT id, username, plan, stripe_subscription FROM users WHERE {field} = ?", (value,)
    ) as cur:
        return await cur.fetchone()


async def _apply(account: aiosqlite.Row, sub: dict[str, Any], db: aiosqlite.Connection) -> None:
    """Set the account's plan from a subscription."""
    items = (sub.get("items") or {}).get("data") or []
    if not items:
        return
    item = items[0]
    plan = _plan_for((item.get("price") or {}).get("product"))
    if plan is None:
        print(f"Stripe subscription {sub.get('id')} is for a product with no plan here; ignored")
        return
    ours = account["stripe_subscription"] == sub.get("id")
    if sub.get("status") in _ACTIVE:
        end = sub.get("current_period_end") or item.get("current_period_end")
        until = (datetime.fromtimestamp(end, timezone.utc) + _GRACE).isoformat() if end else None
        await db.execute(
            "UPDATE users SET plan = ?, plan_until = ?, plan_seats = ?, stripe_subscription = ? WHERE id = ?",
            (plan, until, int(item.get("quantity") or 1), sub.get("id"), account["id"]),
        )
        detail = f"{plan} until {until[:10]}" if until else plan
    elif ours:  # ended. A plan given another way, such as by an admin, is left alone
        await db.execute(
            "UPDATE users SET plan = 'free', plan_until = NULL, plan_seats = 1, stripe_subscription = NULL WHERE id = ?",
            (account["id"],),
        )
        detail = f"free: subscription {sub.get('status')}"
    else:
        return
    await log_admin(db, None, "Stripe", "user.plan", "user", account["id"], account["username"], detail)


@router.post("/stripe", status_code=200)
async def stripe_webhook(request: Request, db: aiosqlite.Connection = Depends(get_db)) -> dict[str, bool]:
    """Stripe's notifications about checkouts and subscriptions. Set this address as a webhook in Stripe."""
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=404, detail="Not Found")
    payload = await request.body()
    if not verify(payload, request.headers.get("stripe-signature", ""), STRIPE_WEBHOOK_SECRET):
        raise HTTPException(status_code=400, detail={"code": "BAD_SIGNATURE", "message": "Signature check failed.", "details": {}})
    event = json.loads(payload)
    cur = await db.execute(
        "INSERT OR IGNORE INTO stripe_events (id, received_at) VALUES (?, ?)",
        (event.get("id"), datetime.now(timezone.utc).isoformat()),
    )
    if cur.rowcount == 0:
        return {"received": True}  # handled before
    obj = (event.get("data") or {}).get("object") or {}
    kind = event.get("type", "")
    try:
        if kind == "checkout.session.completed":
            account = await _account_for("id", obj.get("client_reference_id"), db)
            if account and obj.get("customer"):
                await db.execute("UPDATE users SET stripe_customer = ? WHERE id = ?", (obj["customer"], account["id"]))
                if obj.get("subscription"):
                    sub = await fetch_subscription(obj["subscription"])
                    if sub:
                        await _apply(account, sub, db)
        elif kind.startswith("customer.subscription."):
            account = await _account_for("stripe_customer", obj.get("customer"), db)
            if account:
                sub = await fetch_subscription(obj["id"]) or obj
                await _apply(account, sub, db)
    except Exception:
        await db.rollback()  # Stripe sends it again later
        raise
    await db.commit()
    return {"received": True}
