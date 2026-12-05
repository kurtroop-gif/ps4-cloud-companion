import secrets
import time

from server.config import LINK_TTL
from server.models.devices import console_key


class Devices:
    async def init_device(self, name: str | None) -> tuple[str, str]:
        device_id = secrets.token_urlsafe(32)
        now = int(time.time())
        async with self.lock:
            async with self.connection.execute(
                "DELETE FROM devices WHERE code IS NOT NULL AND expires_at <= ?", (now,)
            ):
                pass
            for _ in range(20):
                code = f"{secrets.randbelow(1_000_000):06d}"
                row = await self.one(
                    """INSERT INTO devices (device_id, console_name, code, expires_at)
                       VALUES (?, ?, ?, ?) ON CONFLICT(code) DO NOTHING RETURNING code""",
                    (device_id, name, code, now + LINK_TTL),
                )
                if row:
                    return code, device_id
        raise RuntimeError("No pairing code available")

    async def link_device(self, code: str, user_id: int) -> bool:
        async with self.transaction():
            row = await self.one(
                """UPDATE devices SET telegram_id = ?, api_token = ?, code = NULL
                   WHERE code = ? AND expires_at > ? RETURNING device_id""",
                (user_id, secrets.token_urlsafe(32), code, int(time.time())),
            )
            if row is not None:
                await self.connection.execute("INSERT OR IGNORE INTO users (telegram_id) VALUES (?)", (user_id,))
        return row is not None

    async def poll_device(self, device_id: str):
        async with self.lock:
            return await self.one(
                """SELECT api_token, telegram_id FROM devices
                   WHERE device_id = ? AND (api_token IS NOT NULL OR expires_at > ?)""",
                (device_id, int(time.time())),
            )

    async def device_for_token(self, token):
        async with self.lock:
            return await self.one(
                "SELECT device_id, telegram_id FROM devices WHERE api_token = ? AND telegram_id IS NOT NULL",
                (token,),
            )

    async def list_devices(self, user_id):
        async with self.lock:
            rows = await self.connection.execute_fetchall(
                """SELECT device_id, console_name, expires_at FROM devices
                   WHERE telegram_id = ? AND api_token IS NOT NULL ORDER BY rowid DESC""",
                (user_id,),
            )
        return [{"id": console_key(row["device_id"]),
                 "console_name": row["console_name"], "pairing_requested_at": row["expires_at"] - LINK_TTL}
                for row in rows]

    async def delete_device(self, user_id, public_id):
        async with self.transaction():
            rows = await self.connection.execute_fetchall(
                "SELECT device_id FROM devices WHERE telegram_id = ? AND api_token IS NOT NULL",
                (user_id,),
            )
            for row in rows:
                device_id = row["device_id"]
                if console_key(device_id) == public_id:
                    async with self.connection.execute(
                        "DELETE FROM devices WHERE telegram_id = ? AND device_id = ?", (user_id, device_id)
                    ):
                        pass
                    await self.connection.execute("DELETE FROM recovery_transfers WHERE device_id=?", (device_id,))
                    return True
        return False
