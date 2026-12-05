from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from server.services.accounts import require_access

bearer = HTTPBearer(auto_error=False)

async def current_device(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    device = None
    if credentials and len(credentials.credentials) == 43:
        device = await request.app.state.db.device_for_token(credentials.credentials)
    if device is None:
        raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})
    await require_access(request.app.state, device["telegram_id"])
    return device


Device = Annotated[object, Depends(current_device)]


async def current_user(device: Device) -> int:
    return device["telegram_id"]


User = Annotated[int, Depends(current_user)]
