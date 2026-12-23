"""Accounts, passwords and sessions.

Browsers hold the session in an HttpOnly cookie. Scripts and agents send the same
kind of token as `Authorization: Bearer <token>`.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

import aiosqlite
import jwt
from fastapi import Depends, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.requests import HTTPConnection, Request

from .config import ALGORITHM, ALLOW_SIGNUP, ALLOWED_EMAIL_DOMAINS, SECRET_KEY
from .database import get_db
from .errors import forbidden, too_many_requests, unauthorized
from .oidc import Identity

COOKIE = "wb_session"
SESSION_SECONDS = 30 * 24 * 3600
MIN_PASSWORD, MAX_PASSWORD = 10, 200
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}")

_bearer = HTTPBearer(auto_error=False)  # makes the API docs offer a token field


@dataclass
class User:
    id: str
    username: str
    token_version: int
    has_password: bool = True  # false for accounts that only sign in through a provider
    is_admin: bool = False
    disabled: bool = False


DISABLED = "This account has been turned off. Ask a site admin."


# ---------- Passwords ----------

_hash_slots = asyncio.Semaphore(4)  # each hash needs about 16 MB


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5, maxmem=64 * 1024 * 1024, dklen=32)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return f"scrypt${salt.hex()}${_scrypt(password, salt).hex()}"


def _matches(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(digest))


_NO_USER = hash_password(uuid.uuid4().hex)  # so unknown usernames take as long as wrong passwords


def check_new_password(password: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"Use a password of at least {MIN_PASSWORD} characters.")


# ---------- Accounts ----------

async def find_user(username: str, db: aiosqlite.Connection) -> Optional[aiosqlite.Row]:
    async with db.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)) as cur:
        return await cur.fetchone()


async def create_user(username: str, password: str, db: aiosqlite.Connection) -> User:
    """Raises ValueError with a message for the user if the details are not acceptable."""
    username = username.strip().lower()
    if not _USERNAME.fullmatch(username):
        raise ValueError("Usernames are 3 to 32 letters, digits, dots, dashes or underscores.")
    check_new_password(password)
    async with _hash_slots:
        hashed = await run_in_threadpool(hash_password, password)
    user = User("usr_" + uuid.uuid4().hex, username, 0)
    try:
        await db.execute(
            "INSERT INTO users (id, username, password_hash, token_version, created_at) VALUES (?, ?, ?, 0, ?)",
            (user.id, username, hashed, datetime.now(timezone.utc).isoformat()),
        )
        await db.commit()
    except aiosqlite.IntegrityError:
        raise ValueError("That username is taken.")
    return user


async def set_password(user_id: str, password: str, db: aiosqlite.Connection) -> User:
    """Change a password and end every existing session."""
    check_new_password(password)
    async with _hash_slots:
        hashed = await run_in_threadpool(hash_password, password)
    await db.execute(
        "UPDATE users SET password_hash = ?, token_version = token_version + 1 WHERE id = ?", (hashed, user_id)
    )
    await db.commit()
    async with db.execute("SELECT * FROM users WHERE id = ?", (user_id,)) as cur:
        row = await cur.fetchone()
    return _user(row)


def _user(row: aiosqlite.Row) -> User:
    return User(
        row["id"], row["username"], row["token_version"], bool(row["password_hash"]),
        bool(row["is_admin"]), bool(row["disabled_at"]),
    )


# ---------- Accounts at other providers ----------

async def user_for_identity(who: Identity, db: aiosqlite.Connection) -> Optional[User]:
    async with db.execute(
        "SELECT users.* FROM identities JOIN users ON users.id = user_id WHERE issuer = ? AND subject = ?",
        (who.issuer, who.subject),
    ) as cur:
        row = await cur.fetchone()
    return _user(row) if row else None


async def link_identity(user_id: str, who: Identity, db: aiosqlite.Connection) -> None:
    """Raises IntegrityError if either side is already linked to something else.

    A verified email also turns on the AI chat, which the plan's limits then control,
    unless a site admin has taken it away.
    """
    await db.execute(
        "INSERT INTO identities (issuer, subject, user_id, email, created_at) VALUES (?, ?, ?, ?, ?)",
        (who.issuer, who.subject, user_id, who.email, datetime.now(timezone.utc).isoformat()),
    )
    if who.email:
        await db.execute("UPDATE users SET can_use_ai = 1 WHERE id = ? AND ai_blocked = 0", (user_id,))


async def may_join(who: Identity, db: aiosqlite.Connection) -> bool:
    if ALLOW_SIGNUP or (who.domain and who.domain in ALLOWED_EMAIL_DOMAINS):
        return True
    if not who.email:
        return False
    async with db.execute("SELECT 1 FROM invites WHERE email = ?", (who.email,)) as cur:
        return await cur.fetchone() is not None


async def create_user_for_identity(who: Identity, db: aiosqlite.Connection) -> User:
    base = re.sub(r"[^a-z0-9._-]+", "-", (who.email or "").partition("@")[0].lower() or who.name.lower())
    base = re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", base)[:24]
    if len(base) < 3:
        base = f"user-{base}" if base else "user"
    for attempt in range(30):
        # kim, kim2, kim3 ... then a random ending if the name is very popular
        username = base + ("" if not attempt else str(attempt + 1) if attempt < 20 else "-" + secrets.token_hex(3))
        user = User("usr_" + uuid.uuid4().hex, username, 0, has_password=False)
        if await find_user(username, db):
            continue
        await db.execute(
            "INSERT INTO users (id, username, password_hash, token_version, created_at) VALUES (?, ?, '', 0, ?)",
            (user.id, username, datetime.now(timezone.utc).isoformat()),
        )
        await link_identity(user.id, who, db)
        await db.execute("DELETE FROM invites WHERE email = ?", (who.email,))
        await db.commit()
        return user
    raise RuntimeError("no free username")


class _Limiter:
    """Counts attempts in memory over a sliding window."""

    def __init__(self, limit: int, seconds: int) -> None:
        self.limit, self.seconds = limit, seconds
        self.seen: defaultdict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        if len(self.seen) > 10_000:
            self.seen = defaultdict(deque, {k: v for k, v in self.seen.items() if v and v[-1] > now - self.seconds})
        times = self.seen[key]
        while times and times[0] <= now - self.seconds:
            times.popleft()
        if len(times) >= self.limit:
            raise too_many_requests("Too many attempts. Wait a few minutes and try again.")

    def add(self, key: str) -> None:
        self.seen[key].append(time.monotonic())


_failed_by_name = _Limiter(10, 15 * 60)
_failed_by_address = _Limiter(50, 15 * 60)
signups = _Limiter(10, 60 * 60)
lookups = _Limiter(30, 60 * 60)  # names that turned out not to exist


def address(conn: HTTPConnection) -> str:
    return conn.client.host if conn.client else "unknown"


async def authenticate(conn: HTTPConnection, username: str, password: str, db: aiosqlite.Connection) -> User:
    ip = address(conn)
    name_key = f"{ip} {username.strip().lower()}"
    _failed_by_name.check(name_key)
    _failed_by_address.check(ip)
    row = await find_user(username, db)
    async with _hash_slots:
        ok = await run_in_threadpool(_matches, password, row["password_hash"] if row and row["password_hash"] else _NO_USER)
    if not (row and row["password_hash"] and ok):
        _failed_by_name.add(name_key)
        _failed_by_address.add(ip)
        raise unauthorized("Wrong username or password.")
    if row["disabled_at"]:  # said only to someone who knows the password
        raise forbidden(DISABLED)
    return _user(row)


# ---------- Sessions ----------

def create_token(user: User) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": user.id, "ver": user.token_version, "iat": now, "exp": now + SESSION_SECONDS},
        SECRET_KEY, algorithm=ALGORITHM,
    )


async def user_for_token(token: Optional[str], db: aiosqlite.Connection) -> Optional[User]:
    if not token:
        return None
    try:
        claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "ver"]})
    except jwt.InvalidTokenError:
        return None
    async with db.execute("SELECT * FROM users WHERE id = ?", (claims["sub"],)) as cur:
        row = await cur.fetchone()
    if not row or row["token_version"] != claims["ver"] or row["disabled_at"]:
        return None
    return _user(row)


def require_same_origin(conn: HTTPConnection) -> None:
    """Stop other websites from acting through a visitor's cookie."""
    origin = conn.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != conn.headers.get("host", "").lower():
        raise forbidden("Requests from other sites are not allowed.")


def read_token(conn: HTTPConnection) -> Optional[str]:
    scheme, _, value = conn.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value:
        return value.strip()
    cookie = conn.cookies.get(COOKIE)
    if cookie and (conn.scope["type"] == "websocket" or conn.scope["method"] not in ("GET", "HEAD", "OPTIONS")):
        require_same_origin(conn)
    return cookie


async def get_current_user(
    request: Request,
    _: Optional[HTTPAuthorizationCredentials] = Security(_bearer),
    db: aiosqlite.Connection = Depends(get_db),
) -> User:
    user = await user_for_token(read_token(request), db)
    if not user:
        raise unauthorized("Sign in to continue.")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise forbidden("Only site admins can do that.")
    return user


async def get_current_client(user: User = Depends(get_current_user)) -> str:
    """The signed-in user's id, recorded as the author of events."""
    return user.id
