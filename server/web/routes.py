import base64
import hashlib
import re
from html import escape
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse

from server.models.devices import console_key
from server.models.saves import save_info
from server.schemas.web import PlanChange
from server.security import TITLE_PATTERN
from server.services.accounts import list_accounts, require_access
from server.services.client_releases import installer_url
from server.services.donations import DONATION_NOTICE
from server.services.file_limits import limit_http_files
from server.services.library import download_save, grouped_library
from server.services.plans import BETA_STATUS, change_plan, effective_plan, game_limit, plan_status
from server.services.restore import enqueue_cloud, restore_queued_message
from server.web.auth import WebUser, session_owner

router = APIRouter()

PAGE_SIZE = 50
WEB_ROOT = Path(__file__).parent
ASSETS = WEB_ROOT / "static"
CSS = "\n" + (ASSETS / "dashboard.css").read_text(encoding="utf-8")
JS = "".join((ASSETS / name).read_text(encoding="utf-8") for name in (
    "library.js", "recovery.js", "save_export.js", "support.js", "dashboard.js",
))


def csp_hash(content):
    return "'sha256-" + base64.b64encode(hashlib.sha256(content.encode()).digest()).decode() + "'"


JS_INTEGRITY = csp_hash(JS).strip("'")
JS_PATH = "/dashboard/assets/dashboard.js"
HTML = (WEB_ROOT / "templates" / "index.html").read_text(encoding="utf-8").replace(
    "{{ dashboard_css }}", CSS
).replace("{{ dashboard_js_path }}", JS_PATH).replace("{{ dashboard_js_integrity }}", JS_INTEGRITY)


@router.get(JS_PATH, include_in_schema=False)
async def dashboard_script():
    return Response(JS, media_type="text/javascript", headers={
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
    })


CSP = (
    "default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'; "
    "frame-ancestors 'self' https://web.telegram.org; "
    f"style-src {csp_hash(CSS)}; script-src '{JS_INTEGRITY}'"
)

@router.get("/dashboard", response_class=HTMLResponse)
@router.head("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard(request: Request):
    owner = await session_owner(request)
    if owner is not None:
        await require_access(request.app.state, owner)
    url = installer_url(request.app.state)
    installer = f'<a href="{escape(url)}">Скачать установщик PS4</a>' if url else ""
    settings = request.app.state.settings
    wallets = "".join(
        f'<li>{network} <code>{escape(address)}</code> '
        '<button type="button" data-copy-wallet>Копировать</button></li>'
        for network, address in settings.donation_wallets
    )
    plan_block = "" if settings.beta_donate_mode else (
        '<div><p id="plan" class="muted"></p>'
        '<a id="pro-purchase" hidden>Оформить или продлить Pro</a></div>'
    )
    page = (HTML.replace("{{ installer }}", installer)
            .replace("{{ plan_block }}", plan_block)
            .replace("{{ donation_notice }}", DONATION_NOTICE)
            .replace("{{ wallets }}", wallets or "<li>Адреса пока не настроены.</li>"))
    return HTMLResponse(page, headers={
        "Content-Security-Policy": CSP,
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })

def save_page(saves):
    return {
        "saves": [{**save_info(row), "pinned": bool(row["pinned"]), "encrypted": row["filename"].endswith(".ps4cs")} for row in saves[:PAGE_SIZE]],
        "next": saves[PAGE_SIZE - 1]["id"] if len(saves) > PAGE_SIZE else None,
    }


@router.get("/dashboard/api/library")
async def library(request: Request, response: Response, user_id: WebUser,
                  before: Annotated[int | None, Query(ge=1, lt=2**63)] = None):
    state = request.app.state
    status = await plan_status(state, user_id)
    plan, expires = status
    limit = game_limit(plan)
    saves = await state.db.list_saves(user_id, PAGE_SIZE + 1, before=before, game_limit=limit)
    games = await state.db.list_games(user_id, limit)
    consoles = await state.db.list_devices(user_id)
    response.headers["Cache-Control"] = "no-store"
    plan_info = {}
    if plan == "pro" or expires:
        plan_info.update(pro_expires_at=expires, plan_detail=status.detail)
    if state.settings.beta_donate_mode:
        plan_info["plan_label"] = BETA_STATUS
    elif state.pro_bot_url and (plan == "free" or (plan == "pro" and expires)):
        plan_info["pro_bot_url"] = state.pro_bot_url
    return {
        "plan": plan,
        **plan_info,
        "consoles": consoles,
        "libraries": await grouped_library(state.db, user_id, limit, consoles),
        "games": [{"title_id": row["title_id"], "game_title": save_info(row)["game_title"],
                   "save_count": row["save_count"]} for row in games],
        **save_page(saves),
    }


@router.get("/dashboard/api/games/{title_id}/saves")
async def game_saves(request: Request, response: Response, title_id: str, user_id: WebUser,
                     before: Annotated[int | None, Query(ge=1, lt=2**63)] = None,
                     console_id: Annotated[str | None, Query(max_length=64)] = None,
                     ps4_user_id: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None):
    if not TITLE_PATTERN.fullmatch(title_id):
        raise HTTPException(404, "Игра не найдена.")
    state = request.app.state
    plan = await effective_plan(state, user_id)
    scope = None
    if console_id == "legacy":
        scope = (None, ps4_user_id)
    elif console_id is not None:
        sources = await state.db.source_devices(user_id)
        device_id = next((row["device_id"] for row in sources if console_key(row["device_id"]) == console_id), None)
        if device_id is None:
            raise HTTPException(404, "Консоль не найдена.")
        scope = (device_id, ps4_user_id)
    elif ps4_user_id is not None:
        raise HTTPException(400, "Укажите консоль профиля.")
    saves = await state.db.list_saves(user_id, PAGE_SIZE + 1, before=before, title_id=title_id,
                                     game_limit=game_limit(plan), scope=scope)
    response.headers["Cache-Control"] = "no-store"
    return save_page(saves)


async def web_admin(request: Request, user_id: WebUser):
    if user_id not in request.app.state.settings.admin_ids:
        raise HTTPException(403, "Доступно только администратору.")


AdminOnly = Annotated[None, Depends(web_admin)]


@router.get("/dashboard/api/admin/users")
async def admin_users(request: Request, response: Response, admin: AdminOnly,
                      offset: Annotated[int, Query(ge=0, lt=2**63)] = 0):
    accounts = await list_accounts(request.app.state, limit=PAGE_SIZE + 1, offset=offset)
    response.headers["Cache-Control"] = "no-store"
    return {"users": accounts[:PAGE_SIZE], "next": offset + PAGE_SIZE if len(accounts) > PAGE_SIZE else None}


@router.patch("/dashboard/api/admin/users/{telegram_id}/plan", status_code=204)
async def update_plan(request: Request, telegram_id: int, payload: PlanChange, admin: AdminOnly):
    if not 1 <= telegram_id < 2**63 or not await change_plan(request.app.state, telegram_id, payload.plan):
        raise HTTPException(404, "Пользователь не найден.")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete("/dashboard/api/consoles/{console_id}", status_code=204)
async def delete_console(request: Request, console_id: str, user_id: WebUser):
    state = request.app.state
    async with state.user_locks[user_id]:
        if not re.fullmatch(r"[0-9a-f]{64}", console_id) or not await state.db.delete_device(user_id, console_id):
            raise HTTPException(404, "Консоль не найдена.")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/dashboard/api/saves/{save_id}/download")
async def download(request: Request, save_id: int, user_id: WebUser):
    response = await download_save(request, user_id, save_id)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.patch("/dashboard/api/saves/{save_id}/pin")
async def pin(request: Request, save_id: int, pinned: bool, user_id: WebUser):
    if not 1 <= save_id < 2**63:
        raise HTTPException(404, "Сохранение не найдено.")
    state = request.app.state
    async with state.user_locks[user_id]:
        row = await state.db.pin_save(user_id, save_id, pinned)
    if row is None:
        raise HTTPException(404, "Сохранение не найдено.")
    return {"id": save_id, "pinned": pinned, "removed": []}

@router.post("/dashboard/api/saves/{save_id}/restore", status_code=201)
async def restore_save(request: Request, save_id: int, user_id: WebUser):
    limit_http_files(request, user_id)
    job, title_id = await enqueue_cloud(request.app.state, user_id, save_id)
    return {"id": job, "message": restore_queued_message(title_id)}
