from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from server.security import TITLE_PATTERN
from server.services.catalog import VERSION
from server.services.catalog import search as search_cheat_index

router = APIRouter()

@router.get("/titles/{title_id}/regions")
async def title_regions(request: Request, title_id: str):
    if not TITLE_PATTERN.fullmatch(title_id):
        raise HTTPException(400, "title_id must match CUSAxxxxx")
    source, regions = await request.app.state.db.title_regions(title_id)
    if source is None:
        raise HTTPException(404, "Unknown title")
    return {"title_id": title_id, "group_id": source["group_id"],
            "region": source["region"], "game_name": source["game_name"],
            "regions": [dict(region) for region in regions]}

@router.get("/cheats/search")
async def search_cheats(request: Request, title_id: str, version: str,
                        limit: Annotated[int, Query(ge=1, le=50)] = 20):
    if not TITLE_PATTERN.fullmatch(title_id) or not VERSION.fullmatch(version):
        raise HTTPException(400, "Expected CUSAxxxxx and version NN.NN")
    return {"title_id": title_id, "version": version,
            "cheats": await search_cheat_index(request.app.state.db, title_id, version, limit)}
