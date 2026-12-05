"""Shared console, profile and game grouping for save libraries."""


from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from server.models.devices import console_key
from server.models.saves import save_info
from server.services.downloads import attachment_options


async def grouped_library(db, user_id, limit, consoles):
    branches = {device["id"]: {"id": device["id"], "name": device["console_name"] or "PS4",
                               "profiles": {}} for device in consoles}
    for row in await db.profiles(user_id):
        branch = branches.get(console_key(row["device_id"]))
        if branch is not None:
            branch["profiles"][row["ps4_user_id"]] = {
                "id": row["ps4_user_id"], "name": row["ps4_user_name"], "games": [],
            }
    for row in await db.profile_games(user_id, limit):
        key = console_key(row["source_device_id"])
        branch = branches.setdefault(key, {
            "id": key, "name": "Консоль не указана" if key == "legacy" else "Отвязанная PS4",
            "profiles": {},
        })
        profile = branch["profiles"].setdefault(row["ps4_user_id"], {
            "id": row["ps4_user_id"], "name": row["ps4_user_name"] or "Профиль не указан",
            "games": [],
        })
        profile["games"].append({"title_id": row["title_id"],
                                 "game_title": save_info(row)["game_title"],
                                 "save_count": row["save_count"]})
    return [{**branch, "profiles": list(branch["profiles"].values())}
            for branch in branches.values()]


class SaveFileResponse(FileResponse):
    def __init__(self, path, lock, filename):
        super().__init__(path, media_type="application/zip" if filename.endswith(".zip") else "application/octet-stream",
                         **attachment_options(filename))
        self.lock = lock

    async def __call__(self, scope, receive, send):
        async with self.lock:
            if not self.path.is_file():
                await JSONResponse({"detail": "Save not found"}, status_code=404)(
                    scope, receive, send
                )
                return
            await super().__call__(scope, receive, send)


async def download_save(request: Request, user_id: int, save_id: int, title_id: str | None = None):
    state = request.app.state
    if not 1 <= save_id < 2**63:
        raise HTTPException(404, "Save not found")
    row = await state.db.get_save(user_id, save_id)
    if row is None or (title_id is not None and row["title_id"] != title_id):
        raise HTTPException(404, "Save not found")
    path = state.storage / str(user_id) / row["title_id"] / row["filename"]
    return SaveFileResponse(path, state.user_locks[user_id], f"{row['title_id']}{path.suffix}")
