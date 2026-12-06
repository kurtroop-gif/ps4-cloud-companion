import hashlib
import re
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from server.schemas.web import WebLink
from server.services.accounts import require_access
from server.services.network import dashboard_origin

router = APIRouter()

LINK_TTL = 300
SESSION_TTL = 3600
COOKIE = "ps4cc_dashboard"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


async def issue_link(db, url, user_id):
    origin = dashboard_origin(url)
    if origin is None:
        return None
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    await db.store_web_link(digest(token), user_id, now, now + LINK_TTL)
    return f"{origin}/dashboard#token={token}"


async def session_owner(request: Request):
    token = request.cookies.get(COOKIE, "")
    if TOKEN.fullmatch(token):
        return await request.app.state.db.web_user(digest(token), int(time.time()))
    return None


async def web_user(request: Request):
    user_id = await session_owner(request)
    if user_id is None:
        raise HTTPException(401, "Откройте новую ссылку через /web.")
    await require_access(request.app.state, user_id)
    return user_id


WebUser = Annotated[int, Depends(web_user)]


def session_cookie_options(request: Request):
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": request.url.scheme == "https" or request.app.state.settings.dashboard_base_url.startswith("https:"),
    }


@router.post("/dashboard/api/session", status_code=204)
async def exchange_session(request: Request, payload: WebLink):
    purpose = " ".join(request.headers.get(key, "") for key in ("sec-purpose", "purpose")).lower()
    if "prefetch" in purpose or "prerender" in purpose:
        raise HTTPException(425, "Откройте ссылку в браузере.", headers={"Cache-Control": "no-store"})
    if not TOKEN.fullmatch(payload.token):
        raise HTTPException(401, "Недействительная ссылка.")
    state = request.app.state
    session = secrets.token_urlsafe(32)
    now = int(time.time())
    user_id = await state.db.exchange_web_link(digest(payload.token), digest(session), now, now + SESSION_TTL)
    if user_id is None:
        raise HTTPException(401, "Ссылка истекла или уже использована.")
    try:
        await require_access(state, user_id)
    except HTTPException:
        await state.db.delete_web_session(digest(session))
        raise
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    cookie_options = session_cookie_options(request)
    response.delete_cookie(COOKIE, path="/dashboard/api", **cookie_options)
    response.delete_cookie(COOKIE, path="/dashboard", **cookie_options)
    response.set_cookie(COOKIE, session, max_age=SESSION_TTL, path="/", **cookie_options)
    return response


@router.delete("/dashboard/api/session", status_code=204)
async def end_session(request: Request, user_id: WebUser):
    await request.app.state.db.delete_web_session(digest(request.cookies[COOKIE]))
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    for path in ("/", "/dashboard", "/dashboard/api"):
        response.delete_cookie(COOKIE, path=path, **session_cookie_options(request))
    return response
