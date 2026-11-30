"""Access guard for the desktop application (TERRAFORGE_DESKTOP_TOKEN).

The desktop launcher runs the server on 127.0.0.1 with a random per-session token. Every request must then carry
that token: as the ``tf_desktop`` cookie (set once by ``/desktop/session?token=…``, which the application window
opens first) or in the ``X-TerraForge-Desktop-Token`` header (used by the launcher's own health check). Other local
users and processes, and web pages trying to reach the local port (including DNS-rebinding attacks), get 401.
"""

from __future__ import annotations

import hmac

from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from .config import get_settings

COOKIE = "tf_desktop"
HEADER = "x-terraforge-desktop-token"

_BLOCKED = ("<!doctype html><meta charset='utf-8'><title>TerraForge GIS</title>"
            "<p style='font-family:sans-serif;margin:3em'>This TerraForge GIS server belongs to a desktop session. "
            "Open it from the TerraForge GIS application.</p>")


def _ok(given: str | None, token: str) -> bool:
    return bool(given) and hmac.compare_digest(given.encode(), token.encode())


async def desktop_guard(request, call_next):
    token = get_settings().desktop_token
    if not token:
        return await call_next(request)
    if request.url.path == "/desktop/session":
        if not _ok(request.query_params.get("token"), token):
            return HTMLResponse(_BLOCKED, status_code=401)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=False, path="/")
        return resp
    if _ok(request.cookies.get(COOKIE), token) or _ok(request.headers.get(HEADER), token):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Desktop session token required"}, status_code=401)
    return HTMLResponse(_BLOCKED, status_code=401)
