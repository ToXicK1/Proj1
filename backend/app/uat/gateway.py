"""The UAT gateway (Phase 3d): the one way into a UAT preview of the app.

It runs as its own service on its own port, so the app under test is never served from the platform's origin. The
client opens a UAT from the platform (`/__aidlc_uat/open/<preview>`); from then on, every request is checked before
it is forwarded: a valid platform sign-in (the session cookie, looked up like the API does), the person is the
project's client or on its team (administrators oversee; they do not test), the preview is ready and not past its
expiry. The platform's own cookies are removed before a request reaches the app, so the app never sees a session.
The preview sits on a private network that only this gateway joins.

Run with: uvicorn app.uat.gateway:app --host 0.0.0.0 --port 8090
"""

import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from app.core.config import get_settings
from app.core.db import make_engine, make_session_factory

UAT_COOKIE = "aidlc_uat"
CHECK_SECONDS = 30
MAX_BODY = 20_000_000
ALLOWED = ("owner", "professional", "manager")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length", "cookie"}

settings = get_settings()
_factory = None
_checked: dict[tuple[str, str], tuple[float, str]] = {}  # (session, preview) -> (until, target)


def factory():
    global _factory
    if _factory is None:
        _factory = make_session_factory(make_engine(settings.database_url))
    return _factory


def allowed(raw_session: str | None, preview_id: str) -> str | None:
    """The preview's address on its network when this person may use it now, else None."""
    from app.auth import service as auth
    from app.auth.models import User
    from app.collab.service import scope_for
    from app.core.errors import AppError
    from app.qa.models import UatPreview

    if not raw_session:
        return None
    key = (raw_session, preview_id)
    hit = _checked.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        pid = uuid.UUID(preview_id)
    except ValueError:
        return None
    with factory()() as db:
        session_row = auth.find_session(db, raw_session)
        user = db.get(User, session_row.user_id) if session_row else None
        if user is None or user.status != "active" or user.must_change_password:
            return None
        row = db.get(UatPreview, pid)
        if row is None or row.status != "ready" or not row.target or row.expires_at <= datetime.now(UTC):
            return None
        try:
            _, scope = scope_for(db, user, row.project_id)
        except AppError:
            return None
        if scope.kind not in ALLOWED:
            return None
        _checked[key] = (time.monotonic() + CHECK_SECONDS, row.target)
        return row.target


async def open_preview(request: Request) -> Response:
    preview_id = request.path_params["preview_id"]
    if allowed(request.cookies.get(settings.session_cookie_name), preview_id) is None:
        return PlainTextResponse("This UAT is not open to you, or it has ended. Open it again from the platform.",
                                 status_code=403)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(UAT_COOKIE, preview_id, httponly=True, samesite="lax", path="/")
    return response


async def forward(request: Request) -> Response:
    preview_id = request.cookies.get(UAT_COOKIE, "")
    target = allowed(request.cookies.get(settings.session_cookie_name), preview_id) if preview_id else None
    if target is None:
        return PlainTextResponse("Open the UAT from the platform first; it needs you signed in.", status_code=403)
    body = await request.body()
    if len(body) > MAX_BODY:
        return PlainTextResponse("That request is too large for a UAT preview.", status_code=413)
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    url = f"http://{target}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            upstream = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError:
        return PlainTextResponse("The app under test did not answer.", status_code=502)
    out_headers: dict[str, Any] = {k: v for k, v in upstream.headers.items()
                                   if k.lower() not in HOP and k.lower() != "content-encoding"}
    return Response(content=upstream.content, status_code=upstream.status_code, headers=out_headers)


async def health(_: Request) -> Response:
    return PlainTextResponse("ok")


app = Starlette(routes=[
    Route("/__aidlc_uat/health", health),
    Route("/__aidlc_uat/open/{preview_id}", open_preview),
    Route("/{path:path}", forward, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]),
])
