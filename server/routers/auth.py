import aiosqlite
from fastapi import APIRouter, Depends, Request, Response

from .. import auth
from ..auth import User, get_current_user
from ..config import ALLOW_SIGNUP, REQUIRE_HTTPS
from ..database import get_db
from ..errors import bad_request, forbidden
from ..models import Credentials, PasswordChange, SessionOut, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


def _start_session(request: Request, response: Response, user: User) -> UserOut:
    response.set_cookie(
        auth.COOKIE, auth.create_token(user), max_age=auth.SESSION_SECONDS, path="/",
        httponly=True, samesite="lax", secure=REQUIRE_HTTPS or request.url.scheme == "https",
    )
    return UserOut(id=user.id, username=user.username)


@router.get("/me", response_model=SessionOut)
async def me(request: Request, db: aiosqlite.Connection = Depends(get_db)) -> SessionOut:
    user = await auth.user_for_token(auth.read_token(request), db)
    return SessionOut(user=UserOut(id=user.id, username=user.username) if user else None, allow_signup=ALLOW_SIGNUP)


@router.post("/login", response_model=UserOut)
async def login(
    body: Credentials, request: Request, response: Response, db: aiosqlite.Connection = Depends(get_db)
) -> UserOut:
    auth.require_same_origin(request)
    return _start_session(request, response, await auth.authenticate(request, body.username, body.password, db))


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
    return _start_session(request, response, user)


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
    return _start_session(request, response, user)


@router.post("/token", response_model=TokenOut)
async def issue_token(
    body: Credentials, request: Request, db: aiosqlite.Connection = Depends(get_db)
) -> TokenOut:
    """A bearer token for scripts and agents, valid for 30 days."""
    user = await auth.authenticate(request, body.username, body.password, db)
    return TokenOut(token=auth.create_token(user), client_id=user.id)
