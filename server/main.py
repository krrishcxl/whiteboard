import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .backup import run_daily
from . import settings
from .config import DATA_DIR
from .database import init_db, only_server, open_db, open_pool
from .errors import unprocessable
from .routers import admin as admin_router
from .routers import auth as auth_router
from .routers import billing as billing_router
from .routers import comments as comments_router
from .routers import draw as draw_router
from .routers import events as ev_router
from .routers import export as export_router
from .routers import images as images_router
from .routers import members as members_router
from .routers import whiteboards as wb_router
from .routers import ws as ws_router
from .security import SecurityMiddleware

_FRONTEND = Path(__file__).parent.parent / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Path(DATA_DIR).mkdir(parents=True, exist_ok=True)
    async with only_server(), open_pool():
        async with open_db() as db:
            await init_db(db)
        backups = asyncio.create_task(run_daily())
        yield
        backups.cancel()


app = FastAPI(
    title="Whiteboard AI",
    description="Collaborative drawing tool for humans and AI agents",
    version="1.0.0",
    lifespan=lifespan,
)


app.add_middleware(SecurityMiddleware)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict) and "code" in detail:
        content = {"error": detail}
    else:
        content = {"error": {"code": str(exc.status_code), "message": str(detail), "details": {}}}
    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(psycopg.DataError)
async def _bad_value(request: Request, exc: psycopg.DataError) -> JSONResponse:
    """Something PostgreSQL cannot hold, such as text with a NUL character in an address or a search."""
    return await _http_error(request, unprocessable("The request has a value that cannot be used."))


_PREFIX = "/api/v1"
app.include_router(auth_router.router, prefix=_PREFIX)
app.include_router(wb_router.router, prefix=_PREFIX)
app.include_router(ev_router.router, prefix=_PREFIX)
app.include_router(draw_router.router, prefix=_PREFIX)  # answers only while the chat is on
_full_openapi = app.openapi


def _openapi() -> dict:
    """The API docs list the chat only while it is on, which a site admin can change."""
    schema = _full_openapi()
    if settings.chat_enabled():
        return schema
    return {**schema, "paths": {k: v for k, v in schema["paths"].items() if not k.endswith("/draw")}}


app.openapi = _openapi  # type: ignore[method-assign]
app.include_router(export_router.router, prefix=_PREFIX)
app.include_router(images_router.router, prefix=_PREFIX)
app.include_router(members_router.router, prefix=_PREFIX)
app.include_router(comments_router.router, prefix=_PREFIX)
app.include_router(admin_router.router, prefix=_PREFIX)
app.include_router(billing_router.router, prefix=_PREFIX)
app.include_router(ws_router.router, prefix=_PREFIX)


# Browsers may keep files but must check for a newer version before using them;
# otherwise an updated page can run with an outdated script.
_REVALIDATE = {"Cache-Control": "no-cache"}


class _FreshStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(_REVALIDATE)
        return response


app.mount("/static", _FreshStaticFiles(directory=_FRONTEND), name="static")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
async def serve_ui() -> HTMLResponse:
    html = (_FRONTEND / "index.html").read_text(encoding="utf-8")
    if settings.chat_enabled():
        html = html.replace('<body data-chat="off">', '<body data-chat="on">', 1)
    return HTMLResponse(html, headers=_REVALIDATE)
