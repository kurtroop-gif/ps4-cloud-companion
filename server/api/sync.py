"""Queue explicit restores to a linked device and local user."""


import anyio
from aiogram.exceptions import TelegramAPIError
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from server.api.dependencies import Device
from server.services.downloads import attachment_options
from server.services.library import download_save
from server.services.restore import ENCRYPTED_PACKAGE_SUFFIX, require_restore_transport

router = APIRouter()
@router.get("/sync/restore/pending")
async def pending(request: Request, device: Device, ps4_user_id: int, title_id: str | None = None):
    require_restore_transport(request)
    job = await request.app.state.db.pending_restore_job(device["device_id"], title_id, ps4_user_id)
    if not job:
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    # Existing PRX builds use a nonzero wire save_id to select PS4CS decoding.
    encrypted_import = (job["package"] or "").endswith(ENCRYPTED_PACKAGE_SUFFIX)
    response = {"id": job["id"], "slot": job["slot"],
                "save_id": job["save_id"] or (job["id"] if encrypted_import else 0)}
    # Keep legacy filtered replies unchanged. New clients omit title_id.
    if title_id is None:
        response["title_id"] = job["title_id"]
    if job["account_id"]:
        response["account_id"] = job["account_id"]
    return JSONResponse(response, headers={"Cache-Control": "no-store"})


@router.get("/sync/restore/{job_id}/package")
async def package(request: Request, device: Device, job_id: int):
    require_restore_transport(request)
    if not 1 <= job_id < 2**63:
        raise HTTPException(404)
    state = request.app.state
    job = await state.db.get_restore_job(device["device_id"], job_id)
    if not job:
        raise HTTPException(404)
    if not job["package"] and job["save_id"]:
        return await download_save(request, device["telegram_id"], job["save_id"], job["title_id"])
    if not job["package"]:
        raise HTTPException(404)
    path = state.storage / ".restore" / job["package"]
    if not path.is_file():
        raise HTTPException(404)
    encrypted = job["save_id"] or job["package"].endswith(ENCRYPTED_PACKAGE_SUFFIX)
    if encrypted and request.url.scheme != "https":
        raise HTTPException(403, "Для переноса требуется HTTPS.")
    filename = "restore.ps4cs" if encrypted else "restore.sav1"
    return FileResponse(path, media_type="application/octet-stream", **attachment_options(filename))


@router.post("/sync/restore/{job_id}/ack", status_code=204)
async def acknowledge(request: Request, device: Device, job_id: int, success: bool):
    require_restore_transport(request)
    if not 1 <= job_id < 2**63:
        raise HTTPException(404)
    state = request.app.state
    job = await state.db.acknowledge_restore_job(device["device_id"], job_id, success)
    if not job:
        raise HTTPException(404)
    if job["package"]:
        (state.storage / ".restore" / job["package"]).unlink(missing_ok=True)
    bot = getattr(state, "restore_notification_bot", None)
    if bot:
        if success:
            message = ("✅ Сейв записан на PS4! Если игра сейчас открыта — закройте её и запустите заново, "
                       f"чтобы слот появился в меню загрузки.\nСлот: {job['slot']}.")
        else:
            message = f"Не удалось загрузить сейв на PS4 (слот {job['slot']})."
        try:
            with anyio.move_on_after(3):
                await bot.send_message(device["telegram_id"], message, parse_mode=None)
        except TelegramAPIError:
            pass
