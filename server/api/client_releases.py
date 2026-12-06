from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from server.api.dependencies import Device
from server.services.client_releases import (
    DOWNLOAD_PATH, PKG, PRX, SHA256_PATTERN, current_release, release_asset,
)
from server.telegram.client_releases import notify_update

router = APIRouter()
Digest = Annotated[str, Query(pattern=SHA256_PATTERN)]


def require_https(request):
    if request.url.scheme != "https":
        raise HTTPException(403, "HTTPS required")


@router.get(DOWNLOAD_PATH)
@router.head(DOWNLOAD_PATH, include_in_schema=False)
async def download_installer(request: Request):
    response = release_asset(request.app.state.storage, PKG)
    if response is None:
        raise HTTPException(404, "Пакет установщика пока недоступен.")
    return response


@router.get("/api/v1/client/status")
async def status(request: Request, device: Device):
    require_https(request)
    release = current_release(request.app.state.storage)
    return JSONResponse(release.status() if release else {}, headers={"Cache-Control": "no-store"})


@router.get("/api/v1/client/prx/latest")
async def download_prx(request: Request, device: Device, sha256: Digest | None = None):
    require_https(request)
    response = release_asset(request.app.state.storage, PRX, sha256)
    if response is None:
        raise HTTPException(404, "Requested client release unavailable")
    return response


@router.post("/api/v1/client/prx/updated", status_code=204)
async def updated(request: Request, device: Device, sha256: Digest):
    require_https(request)
    state = request.app.state
    release = current_release(state.storage)
    if not release or release.prx_sha256 != sha256:
        raise HTTPException(409, "Client release changed")
    await notify_update(state.restore_notification_bot, device["telegram_id"], release.version)
    return Response(status_code=204)
