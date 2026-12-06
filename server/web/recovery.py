from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import anyio
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from starlette.requests import ClientDisconnect

from server.api.file_response import TemporaryZipResponse
from server.api.key_input import read_key_input
from server.api.save_export import clean_zip_response
from server.services.key_transfers import queue_key
from server.services.adaptation import public_target
from server.services.file_limits import limit_http_files
from server.services.recovery import RECOVERY_KIT, recover_save
from server.services.recovery_keys import escrow_available, escrow_devices, export_config, set_escrow
from server.services.save_export import export_options
from server.services.restore import restore_queued_message
from server.web.auth import WebUser
from server.web.routes import ASSETS, CSS, WEB_ROOT, csp_hash

router = APIRouter()

KEYS_JS = "\n" + (ASSETS / "recovery_keys.js").read_text(encoding="utf-8")
KEYS_HTML = (WEB_ROOT / "templates" / "recovery_keys.html").read_text(encoding="utf-8").replace(
    "{{ dashboard_css }}", CSS
).replace("{{ recovery_js }}", KEYS_JS)


@router.get("/dashboard/recovery-keys", response_class=HTMLResponse)
async def recovery_keys_page(user_id: WebUser):
    return HTMLResponse(KEYS_HTML, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": (
            "default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'; "
            f"frame-ancestors 'none'; style-src {csp_hash(CSS)}; script-src {csp_hash(KEYS_JS)}"
        ),
    })


@router.get("/dashboard/api/recovery")
async def recovery_options(request: Request, response: Response, user_id: WebUser):
    response.headers["Cache-Control"] = "no-store"
    targets = await request.app.state.db.targets(user_id)
    return {
        "kit": RECOVERY_KIT,
        "escrow_available": escrow_available(request.app.state.settings),
        "devices": await escrow_devices(request.app.state, user_id),
        "targets": [public_target(row) for row in targets
                    if row["account_id"] and row["account_id"] != "0000000000000000"],
    }


def require_recovery_https(request):
    if request.url.scheme != "https":
        raise HTTPException(403, "Для переноса требуется HTTPS.")
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Откройте перенос из дашборда.")


@router.post("/dashboard/api/recovery/devices/{reference}/enable", status_code=204)
async def enable(request: Request, user_id: WebUser, reference: str):
    require_recovery_https(request)
    limit_http_files(request, user_id)
    await set_escrow(request.app.state, user_id, reference, True)


@router.delete("/dashboard/api/recovery/devices/{reference}/key", status_code=204)
async def delete(request: Request, user_id: WebUser, reference: str):
    require_recovery_https(request)
    await set_escrow(request.app.state, user_id, reference, False)


@router.post("/dashboard/api/recovery/devices/{reference}/export")
async def export(request: Request, user_id: WebUser, reference: str):
    require_recovery_https(request)
    limit_http_files(request, user_id)
    return KeyExportResponse(request.app.state, user_id, reference)


class KeyExportResponse(Response):
    def __init__(self, state, owner, reference):
        super().__init__()
        self.state, self.owner, self.reference = state, owner, reference

    async def __call__(self, scope, receive, send):
        async with export_config(self.state, self.owner, self.reference) as data:
            response = Response(data, media_type="text/plain", headers={
                "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="config.ini"',
                "X-Content-Type-Options": "nosniff",
            })
            await response(scope, receive, send)



@router.post("/dashboard/api/saves/{save_id}/recover")
async def recover(request: Request, user_id: WebUser, save_id: int, profile: int,
                  action: Literal["download", "queue"], use_stored: bool = False):
    require_recovery_https(request)
    limit_http_files(request, user_id)
    key = bytearray()
    directory = TemporaryDirectory(prefix="companion-recovery-")
    keep = False
    try:
        with anyio.fail_after(10):
            async for chunk in request.stream():
                if len(chunk) > 64 - len(key):
                    raise HTTPException(400, "Ключ должен содержать 64 шестнадцатеричных символа.")
                key.extend(chunk)
        path = Path(directory.name) / "output"
        result = await recover_save(request.app.state, user_id, save_id, profile, action, key, path,
                                    use_stored=use_stored)
        if action == "queue":
            job, title_id = result
            return {"id": job, "message": restore_queued_message(title_id)}
        response = TemporaryZipResponse(path, directory, "", filename=result)
        keep = True
        return response
    except TimeoutError:
        raise HTTPException(408, "Время передачи истекло.") from None
    except ClientDisconnect:
        raise HTTPException(400, "Соединение прервано.") from None
    except OSError:
        raise HTTPException(400, "Не удалось подготовить сохранение.") from None
    finally:
        key[:] = bytes(len(key))
        if not keep:
            directory.cleanup()


@router.post("/dashboard/api/recovery/devices/{reference}/transfer", status_code=204)
async def transfer(request: Request, user_id: WebUser, reference: str):
    require_recovery_https(request)
    limit_http_files(request, user_id)
    raw = bytearray()
    try:
        await read_key_input(request, raw)
        await queue_key(request.app.state, user_id, reference, raw)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    finally:
        raw[:] = bytes(len(raw))


@router.get("/dashboard/api/saves/{save_id}/clean-zip")
async def clean_zip_options(request: Request, response: Response, user_id: WebUser, save_id: int):
    response.headers["Cache-Control"] = "no-store"
    return await export_options(request.app.state, user_id, save_id)


@router.post("/dashboard/api/saves/{save_id}/clean-zip")
async def clean_zip(request: Request, user_id: WebUser, save_id: int, use_stored: bool = False):
    require_recovery_https(request)
    return await clean_zip_response(request, user_id, save_id, use_stored=use_stored)
