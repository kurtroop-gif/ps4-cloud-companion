from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse

from server.services.plans import effective_plan, game_limit

router = APIRouter()
from server.api.dependencies import Device, User
from server.models.saves import save_info
from server.services.library import download_save
from server.services.uploads import store_upload


@router.get("/saves/list")
async def list_saves(request: Request, user_id: User):
    state = request.app.state
    plan = await effective_plan(state, user_id)
    rows = await state.db.list_saves(user_id, game_limit=game_limit(plan))
    return [save_info(row) for row in rows]


@router.post("/saves/upload", status_code=201)
async def upload_save(
    request: Request,
    device: Device,
    title_id: Annotated[str | None, Query(max_length=9)] = None,
    game_name: Annotated[str | None, Query(max_length=200)] = None,
    metadata: Annotated[str | None, Query(max_length=4096)] = None,
):
    return await store_upload(request, device, title_id, game_name, metadata)


@router.get("/saves/download/{save_id}", response_class=FileResponse)
async def download_save_route(request: Request, user_id: User, save_id: int, title_id: str | None = None):
    return await download_save(request, user_id, save_id, title_id)
