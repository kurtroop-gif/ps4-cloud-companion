from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from server.services.accounts import require_access

router = APIRouter()
from server.schemas.devices import DeviceInit


@router.post("/auth/init")
async def init_device(request: Request, response: Response, payload: DeviceInit | None = None):
    code, device_id = await request.app.state.db.init_device(payload.console_name if payload else None)
    response.headers["Cache-Control"] = "no-store"
    return {"code": code, "device_id": device_id}


@router.get("/auth/poll")
async def poll_device(
    request: Request, device_id: Annotated[str, Query(min_length=43, max_length=43)]
):
    row = await request.app.state.db.poll_device(device_id)
    headers = {"Cache-Control": "no-store"}
    if row is None:
        raise HTTPException(404, "Unknown or expired device", headers=headers)
    if row["api_token"] is None:
        return JSONResponse({"status": "pending"}, headers=headers)
    await require_access(request.app.state, row["telegram_id"])
    return JSONResponse({"status": "linked", "api_token": row["api_token"]}, headers=headers)
