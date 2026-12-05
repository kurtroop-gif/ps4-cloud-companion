from server.db.saves import VISIBLE_GAMES
from server.models.devices import console_key


class Profiles:
    async def profile_games(self, user_id, limit):
        async with self.lock:
            return await self.connection.execute_fetchall(
                f"""WITH visible AS ({VISIBLE_GAMES}), grouped AS (
                    SELECT MAX(id) AS latest, COUNT(*) AS save_count
                    FROM saves JOIN visible USING (title_id)
                    WHERE telegram_id = ?
                    GROUP BY source_device_id, ps4_user_id, title_id
                )
                SELECT saves.*, grouped.save_count, title_regions.game_name AS catalog_title
                FROM grouped JOIN saves ON saves.id = grouped.latest
                LEFT JOIN title_regions ON title_regions.title_id = saves.title_id
                ORDER BY saves.id DESC""", (user_id, limit, user_id)
            )

    async def profiles(self, user_id):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """SELECT console_profiles.* FROM console_profiles JOIN devices USING (device_id)
                   WHERE telegram_id = ? ORDER BY ps4_user_name, ps4_user_id""", (user_id,)
            )

    async def source_devices(self, user_id):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """SELECT device_id FROM devices WHERE telegram_id = ?
                   UNION SELECT source_device_id FROM saves
                   WHERE telegram_id = ? AND source_device_id IS NOT NULL""", (user_id, user_id)
            )

    async def upsert_profiles(self, device_id, profiles):
        async with self.connection.executemany(
            """INSERT INTO console_profiles (device_id, ps4_user_id, ps4_user_name, account_id)
               VALUES (?, ?, ?, ?) ON CONFLICT(device_id, ps4_user_id) DO UPDATE SET
               ps4_user_name = CASE
                   WHEN lower(excluded.ps4_user_name) = printf('ps4 %08x', excluded.ps4_user_id)
                   THEN console_profiles.ps4_user_name
                   ELSE excluded.ps4_user_name
               END,
               account_id = coalesce(excluded.account_id, console_profiles.account_id),
               updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
            [(device_id, profile["ps4_user_id"], profile["ps4_user_name"], profile.get("account_id"))
             for profile in profiles],
        ):
            pass

    async def register_profiles(self, device_id, profiles):
        async with self.transaction():
            await self.upsert_profiles(device_id, profiles)

    async def targets(self, owner):
        async with self.lock:
            rows = await self.connection.execute_fetchall(
                """SELECT console_profiles.rowid AS id, console_profiles.*, devices.console_name
                   FROM console_profiles JOIN devices USING(device_id)
                   WHERE devices.telegram_id=? AND devices.api_token IS NOT NULL
                   ORDER BY devices.rowid, ps4_user_name, ps4_user_id""", (owner,),
            )
        return rows

    async def profile_target(self, owner, console, profile):
        async with self.lock:
            rows = await self.connection.execute_fetchall(
                """SELECT console_profiles.*, devices.console_name FROM console_profiles JOIN devices USING(device_id)
                   WHERE telegram_id=? AND api_token IS NOT NULL AND ps4_user_id=?""", (owner, profile)
            )
        return next((row for row in rows if console_key(row["device_id"]) == console), None)

    async def has_restore_profile(self, owner, device, profile):
        async with self.lock:
            return await self.one(
                """SELECT 1 FROM console_profiles JOIN devices USING(device_id)
                   WHERE device_id=? AND ps4_user_id=? AND telegram_id=? AND api_token IS NOT NULL""",
                (device, profile, owner)
            )


    async def saved_profile_account(self, owner, save_id):
        async with self.lock:
            return await self.one(
                """SELECT account_id FROM saves JOIN console_profiles
                   ON saves.source_device_id = console_profiles.device_id
                   AND saves.ps4_user_id = console_profiles.ps4_user_id
                   WHERE saves.telegram_id=? AND saves.id=?""", (owner, save_id)
            )
