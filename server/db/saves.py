from server.config import FREE_GAME_LIMIT
from server.models.saves import GameLimitReached

GAME_ORDER = "ORDER BY MAX(created_at) DESC, MAX(id) DESC"
VISIBLE_GAMES = f"""SELECT title_id FROM saves WHERE telegram_id = ? GROUP BY title_id
                    {GAME_ORDER} LIMIT ?"""


class Saves:
    async def usage(self, user_id: int) -> int:
        async with self.lock:
            row = await self.one(
                "SELECT coalesce(sum(size), 0) AS size FROM saves WHERE telegram_id = ?",
                (user_id,),
            )
        return row["size"]

    async def list_saves(self, user_id: int, limit: int = -1, offset: int = 0, *,
                         before=None, title_id=None, game_limit=-1, scope=None, save_id=None):
        async with self.lock:
            return await self.connection.execute_fetchall(
                f"""WITH visible AS ({VISIBLE_GAMES})
                   SELECT saves.*, title_regions.game_name AS catalog_title, devices.console_name,
                          console_profiles.ps4_user_name AS current_profile_name FROM saves
                   JOIN visible USING (title_id) LEFT JOIN title_regions USING (title_id)
                   LEFT JOIN devices ON devices.device_id = saves.source_device_id
                   LEFT JOIN console_profiles ON console_profiles.device_id = saves.source_device_id
                       AND console_profiles.ps4_user_id = saves.ps4_user_id
                   WHERE saves.telegram_id = ? AND (? IS NULL OR saves.id < ?)
                   AND (? IS NULL OR saves.title_id = ?)
                   AND (? IS NULL OR saves.id = ?)
                   AND (? = 0 OR (saves.source_device_id IS ? AND saves.ps4_user_id IS ?))
                   ORDER BY saves.id DESC LIMIT ? OFFSET ?""",
                (user_id, game_limit, user_id, before, before, title_id, title_id, save_id, save_id,
                 scope is not None, *(scope or (None, None)), limit, offset),
            )

    async def list_games(self, user_id, game_limit):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """WITH games AS (
                    SELECT title_id, COUNT(*) AS save_count, MAX(id) AS latest_id,
                           MAX(created_at) AS updated_at
                    FROM saves WHERE telegram_id = ? GROUP BY title_id
                    ORDER BY updated_at DESC, latest_id DESC LIMIT ?
                )
                SELECT saves.*, games.save_count, title_regions.game_name AS catalog_title
                FROM games JOIN saves ON saves.id = games.latest_id
                LEFT JOIN title_regions ON title_regions.title_id = saves.title_id
                ORDER BY games.updated_at DESC, games.latest_id DESC""",
                (user_id, game_limit),
            )

    async def get_save(self, user_id: int, save_id: int):
        async with self.lock:
            return await self.one(
                "SELECT * FROM saves WHERE telegram_id = ? AND id = ?", (user_id, save_id)
            )

    async def free_game_to_remove(self, user_id, title_id):
        games = await self.connection.execute_fetchall(
            f"""SELECT title_id, MAX(pinned) AS protected FROM saves
                WHERE telegram_id = ? GROUP BY title_id {GAME_ORDER}""",
            (user_id,),
        )
        if len(games) < FREE_GAME_LIMIT or any(game["title_id"] == title_id for game in games):
            return None
        if len(games) == FREE_GAME_LIMIT:
            for game in reversed(games):
                if not game["protected"]:
                    return game["title_id"]
        raise GameLimitReached

    async def add_save(self, user_id: int, title_id: str, game_name: str, filename: str, size: int,
                       *, free=False, game_title=None, save_subtitle=None, dir_name=None, account_id=None,
                       source_device_id=None, ps4_user_id=None, ps4_user_name=None):
        async with self.transaction():
            evicted_title = await self.free_game_to_remove(user_id, title_id) if free else None
            if source_device_id and ps4_user_id is not None:
                await self.upsert_profiles(source_device_id, [{
                    "ps4_user_id": ps4_user_id, "ps4_user_name": ps4_user_name,
                }])
                if account_id:
                    await self.connection.execute(
                        "UPDATE console_profiles SET account_id=? WHERE device_id=? AND ps4_user_id=?",
                        (account_id, source_device_id, ps4_user_id),
                    )
                profile = await self.one(
                    "SELECT ps4_user_name FROM console_profiles WHERE device_id = ? AND ps4_user_id = ?",
                    (source_device_id, ps4_user_id),
                )
                ps4_user_name = profile["ps4_user_name"]
            saved = await self.one(
                """INSERT INTO saves
                   (telegram_id, title_id, game_name, filename, size, game_title, save_subtitle, dir_name,
                    source_device_id, ps4_user_id, ps4_user_name)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
                (user_id, title_id, game_name, filename, size, game_title, save_subtitle, dir_name,
                 source_device_id, ps4_user_id, ps4_user_name),
            )
            removed = await self.connection.execute_fetchall(
                "DELETE FROM saves WHERE telegram_id = ? AND title_id = ? RETURNING *",
                (user_id, evicted_title),
            ) if evicted_title else []
        return saved, removed

    async def pin_save(self, user_id, save_id, pinned):
        async with self.lock:
            return await self.one(
                "UPDATE saves SET pinned = ? WHERE telegram_id = ? AND id = ? RETURNING *",
                (pinned, user_id, save_id),
            )

    async def donor_saves(self, owner, title):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """SELECT filename FROM saves WHERE telegram_id=? AND title_id=?
                   AND filename LIKE '%.zip' ORDER BY id DESC LIMIT 5""", (owner, title)
            )
