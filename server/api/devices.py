import logging
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response
from pydantic import Field

from server.api.dependencies import Device
from server.api.key_input import read_key_input
from server.formats.archive_safety import SaveFormatError
from server.formats.ps4cs import recovery_key
from server.models.devices import console_key
from server.schemas.devices import ConsoleProfile
from server.services.file_limits import limit_http_files
from server.services.key_transfers import fetch_key
from server.services.recovery_keys import escrow_available, store_key

router = APIRouter()
logger = logging.getLogger("uvicorn.error")


def log_backup_status(device, method, status):
    logger.info("Recovery backup PS4 %s %s HTTP %d", console_key(device["device_id"])[:4], method, status)


@router.post("/devices/profiles", status_code=204)
async def register_profiles(request: Request, device: Device,
                            profiles: Annotated[list[ConsoleProfile], Field(max_length=32)]):
    if len({profile.ps4_user_id for profile in profiles}) != len(profiles):
        raise HTTPException(400, "Duplicate profile IDs")
    await request.app.state.db.register_profiles(device["device_id"],
                                                [profile.model_dump() for profile in profiles])


def escrow_context(request, device):
    if request.url.scheme != "https":
        raise HTTPException(403, "Для резервирования ключа требуется HTTPS.")
    return request.app.state, device["telegram_id"], device["device_id"], request.headers["authorization"].partition(" ")[2]


@router.get("/devices/recovery-key")
async def recovery_key_permission(request: Request, device: Device):
    state, *scope = escrow_context(request, device)
    allowed = escrow_available(state.settings) and await state.db.recovery_upload_allowed(*scope)
    status = 204 if allowed else 404
    log_backup_status(device, "GET", status)
    return Response(status_code=status, headers={"Cache-Control": "no-store"})


@router.post("/devices/recovery-key", status_code=204)
async def upload_recovery_key(request: Request, device: Device):
    state, *scope = escrow_context(request, device)
    if not escrow_available(state.settings) or not await state.db.recovery_upload_allowed(*scope):
        log_backup_status(device, "POST", 409)
        raise HTTPException(409, "Резервирование ключа не включено или ключ уже сохранён.")
    raw = bytearray()
    key = None
    try:
        limit_http_files(request, device["telegram_id"])
        await read_key_input(request, raw)
        key = recovery_key(raw)
        if not await store_key(state, *scope, key):
            raise HTTPException(409, "Разрешение изменилось или ключ уже сохранён.")
        log_backup_status(device, "POST", 204)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    except HTTPException as exc:
        log_backup_status(device, "POST", exc.status_code)
        raise
    except SaveFormatError:
        log_backup_status(device, "POST", 400)
        raise HTTPException(400, "Некорректный ключ восстановления.") from None
    finally:
        raw[:] = bytes(len(raw))
        if key is not None:
            key[:] = bytes(len(key))


@router.get("/devices/recovery-transfer")
async def receive_transfer(request: Request, device: Device):
    state, *scope = escrow_context(request, device)
    packet = await fetch_key(state, *scope)
    return Response(packet, status_code=200 if packet else 204, media_type="text/plain",
                    headers={"Cache-Control": "no-store"})


@router.post("/devices/recovery-transfer/{transfer_id}/ack", status_code=204)
async def ack_transfer(request: Request, device: Device, transfer_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]):
    state, *scope = escrow_context(request, device)
    await state.db.ack_recovery_transfer(*scope, transfer_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
