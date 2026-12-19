from starlette.datastructures import URL, MutableHeaders
from starlette.responses import JSONResponse, RedirectResponse

from .config import REQUIRE_HTTPS


class SecurityMiddleware:
    """Adds protective headers and, with REQUIRE_HTTPS, refuses unencrypted traffic.

    Behind a proxy, uvicorn takes the scheme from X-Forwarded-Proto, but only for
    addresses it trusts (see --forwarded-allow-ips).
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        if REQUIRE_HTTPS and scope["scheme"] not in ("https", "wss") and scope["path"] != "/health":
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            elif scope["method"] in ("GET", "HEAD"):
                await RedirectResponse(URL(scope=scope).replace(scheme="https"), 308)(scope, receive, send)
            else:
                error = {"code": "HTTPS_REQUIRED", "message": "Use https:// for this server.", "details": {}}
                await JSONResponse({"error": error}, 403)(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "same-origin"
                if REQUIRE_HTTPS:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        await self.app(scope, receive, send_with_headers)
