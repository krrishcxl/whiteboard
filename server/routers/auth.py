import re
from urllib.parse import urlencode

import aiosqlite
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from .. import auth, oidc
from ..auth import User, get_current_user
from ..config import ALLOW_SIGNUP, REQUIRE_HTTPS
from ..database import get_db
from ..errors import bad_request, forbidden, not_found
from ..models import Credentials, PasswordChange, ProviderOut, SessionOut, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


def _secure(request: Request) -> bool:
    return REQUIRE_HTTPS or request.url.scheme == "https"


def _set_session(request: Request, response: Response, user: User) -> None:
    response.set_cookie(
        auth.COOKIE, auth.create_token(user), max_age=auth.SESSION_SECONDS, path="/",
        httponly=True, samesite="lax", secure=_secure(request),
    )


async def _describe(user: User, db: aiosqlite.Connection) -> UserOut:
    async with db.execute("SELECT issuer FROM identities WHERE user_id = ?", (user.id,)) as cur:
        issuers = {row["issuer"] async for row in cur}
    return UserOut(
        id=user.id, username=user.username, has_password=user.has_password,
        linked=[p.id for p in oidc.PROVIDERS.values() if p.issuer in issuers], is_admin=user.is_admin,
    )


async def _start_session(request: Request, response: Response, user: User, db: aiosqlite.Connection) -> UserOut:
    _set_session(request, response, user)
    return await _describe(user, db)


@router.get("/me", response_model=SessionOut)
async def me(request: Request, db: aiosqlite.Connection = Depends(get_db)) -> SessionOut:
    user = await auth.user_for_token(auth.read_token(request), db)
    return SessionOut(
        user=await _describe(user, db) if user else None,
        allow_signup=ALLOW_SIGNUP,
        providers=[ProviderOut(id=p.id, name=p.name) for p in oidc.PROVIDERS.values()],
    )


@router.post("/login", response_model=UserOut)
async def login(
    body: Credentials, request: Request, response: Response, db: aiosqlite.Connection = Depends(get_db)
) -> UserOut:
    auth.require_same_origin(request)
    user = await auth.authenticate(request, body.username, body.password, db)
    return await _start_session(request, response, user, db)


@router.post("/signup", status_code=201, response_model=UserOut)
async def signup(
    body: Credentials, request: Request, response: Response, db: aiosqlite.Connection = Depends(get_db)
) -> UserOut:
    auth.require_same_origin(request)
    if not ALLOW_SIGNUP:
        raise forbidden("Sign-up is closed. Ask the administrator for an account.")
    auth.signups.check(auth.address(request))
    try:
        user = await auth.create_user(body.username, body.password, db)
    except ValueError as exc:
        raise bad_request(str(exc))
    auth.signups.add(auth.address(request))
    return await _start_session(request, response, user, db)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    auth.require_same_origin(request)
    response.delete_cookie(auth.COOKIE, path="/")


@router.post("/password", response_model=UserOut)
async def change_password(
    body: PasswordChange, request: Request, response: Response,
    user: User = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db),
) -> UserOut:
    """Change your password. Signs out every other session."""
    await auth.authenticate(request, user.username, body.current_password, db)
    try:
        user = await auth.set_password(user.id, body.new_password, db)
    except ValueError as exc:
        raise bad_request(str(exc))
    return await _start_session(request, response, user, db)


def _provider(provider_id: str) -> oidc.Provider:
    if provider_id not in oidc.PROVIDERS:
        raise not_found("Sign-in provider")
    return oidc.PROVIDERS[provider_id]


def _back_to_app(board: str = "", **result: str) -> RedirectResponse:
    """Return the browser to the app, which explains the result (see AUTH_RESULTS in app.js)."""
    url = "/" + (f"?{urlencode(result)}" if result else "") + (f"#{board}" if board else "")
    response = RedirectResponse(url, 303, headers={"Cache-Control": "no-store"})
    response.delete_cookie(oidc.STATE_COOKIE, path="/api/v1/auth/oauth")
    return response


@router.get("/oauth/{provider_id}/start", include_in_schema=False)
async def oauth_start(
    provider_id: str, request: Request, board: str = "", link: bool = False,
    db: aiosqlite.Connection = Depends(get_db),
) -> RedirectResponse:
    provider = _provider(provider_id)
    board = board if re.fullmatch(r"[\w-]{1,200}", board) else ""
    user = await auth.user_for_token(auth.read_token(request), db) if link else None
    if link and not user:
        return _back_to_app(board, auth="expired")
    redirect_uri = str(request.url_for("oauth_callback", provider_id=provider.id))
    try:
        url, state = await oidc.begin(provider, redirect_uri, board, user.id if user else None)
    except oidc.OIDCError as exc:
        print(f"Sign-in error: {exc}")
        return _back_to_app(board, auth="failed")
    response = RedirectResponse(url, 303, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        oidc.STATE_COOKIE, state, max_age=oidc.STATE_SECONDS, path="/api/v1/auth/oauth",
        httponly=True, samesite="lax", secure=_secure(request),
    )
    return response


@router.get("/oauth/{provider_id}/callback", include_in_schema=False)
async def oauth_callback(
    provider_id: str, request: Request, code: str = "", state: str = "", error: str = "",
    db: aiosqlite.Connection = Depends(get_db),
) -> RedirectResponse:
    provider = _provider(provider_id)
    saved = oidc.read_state(request.cookies.get(oidc.STATE_COOKIE), provider, state)
    if not saved:
        return _back_to_app(auth="expired")
    board = saved["board"]
    if error or not code:
        return _back_to_app(board, auth="cancelled" if error == "access_denied" else "failed")
    try:
        who = await oidc.finish(provider, code, saved)
    except oidc.OIDCError as exc:
        print(f"Sign-in error: {exc}")
        return _back_to_app(board, auth="failed")

    user = await auth.user_for_identity(who, db)
    if saved["link"]:
        current = await auth.user_for_token(request.cookies.get(auth.COOKIE), db)
        if not current or current.id != saved["link"]:
            return _back_to_app(board, auth="expired")
        if not user:
            try:
                await auth.link_identity(current.id, who, db)
                await db.commit()
            except aiosqlite.IntegrityError:
                return _back_to_app(board, auth="taken")
        elif user.id != current.id:
            return _back_to_app(board, auth="taken")
        return _back_to_app(board, auth="linked")

    if user and user.disabled:
        return _back_to_app(board, auth="disabled")
    if not user:
        if not await auth.may_join(who, db):
            return _back_to_app(board, auth="not-invited")
        try:
            user = await auth.create_user_for_identity(who, db)
        except aiosqlite.IntegrityError:  # two replies at once
            return _back_to_app(board, auth="failed")
    response = _back_to_app(board)
    _set_session(request, response, user)
    return response


@router.post("/token", response_model=TokenOut)
async def issue_token(
    body: Credentials, request: Request, db: aiosqlite.Connection = Depends(get_db)
) -> TokenOut:
    """A bearer token for scripts and agents, valid for 30 days."""
    user = await auth.authenticate(request, body.username, body.password, db)
    return TokenOut(token=auth.create_token(user), client_id=user.id)
