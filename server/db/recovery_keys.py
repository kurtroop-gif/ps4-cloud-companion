"""Owner- and device-scoped recovery key persistence."""

from server.models.devices import console_key


class RecoveryKeys:
    async def recovery_devices(self, owner):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """SELECT device_id, console_name, recovery_enabled,
                   encrypted_recovery_key IS NOT NULL AS has_key
                   FROM devices WHERE telegram_id=? AND api_token IS NOT NULL ORDER BY rowid DESC""",
                (owner,),
            )

    async def recovery_device(self, owner, reference):
        rows = await self.recovery_devices(owner)
        matches = [row for row in rows if console_key(row["device_id"])[:32] == reference]
        return matches[0] if len(matches) == 1 else None

    async def recovery_upload_allowed(self, owner, device, token):
        async with self.lock:
            return await self.one(
                """SELECT 1 FROM devices WHERE device_id=? AND telegram_id=? AND api_token=?
                   AND recovery_enabled=1 AND encrypted_recovery_key IS NULL""", (device, owner, token)
            ) is not None

    async def store_recovery_key(self, owner, device, token, ciphertext):
        async with self.transaction():
            row = await self.one(
                """UPDATE devices SET encrypted_recovery_key=? WHERE device_id=? AND telegram_id=?
                   AND api_token=? AND recovery_enabled=1 AND encrypted_recovery_key IS NULL
                   RETURNING 1""", (ciphertext, device, owner, token)
            )
        return row is not None

    async def read_recovery_key(self, owner, device):
        async with self.lock:
            return await self.one(
                """SELECT encrypted_recovery_key FROM devices WHERE device_id=? AND telegram_id=?
                   AND api_token IS NOT NULL AND recovery_enabled=1""", (device, owner)
            )

    async def set_recovery_enabled(self, owner, device, enabled):
        async with self.transaction():
            row = await self.one(
                """UPDATE devices SET recovery_enabled=?,
                   encrypted_recovery_key=CASE WHEN ? THEN encrypted_recovery_key ELSE NULL END
                   WHERE device_id=? AND telegram_id=? AND api_token IS NOT NULL
                   AND (NOT ? OR NOT EXISTS (SELECT 1 FROM recovery_transfers t WHERE t.device_id=devices.device_id)) RETURNING 1""",
                (enabled, enabled, device, owner, enabled),
            )
        if row and not enabled:
            async with self.lock:
                await self.connection.execute_fetchall("PRAGMA wal_checkpoint(TRUNCATE)")
        return row is not None

    async def put_recovery_transfer(self, owner, device, transfer_id, encrypted, deadline, now):
        async with self.transaction():
            target = await self.one(
                """UPDATE devices SET recovery_enabled=0 WHERE device_id=? AND telegram_id=?
                   AND api_token IS NOT NULL AND encrypted_recovery_key IS NULL RETURNING 1""", (device, owner)
            )
            if not target:
                return False
            await self.connection.execute("DELETE FROM recovery_transfers WHERE device_id=? AND expires_at<=?",
                                          (device, now))
            row = await self.one(
                """INSERT INTO recovery_transfers VALUES (?, ?, ?, ?)
                   ON CONFLICT(device_id) DO NOTHING RETURNING 1""", (device, transfer_id, encrypted, deadline)
            )
            return row is not None

    async def get_recovery_transfer(self, owner, device, token, now):
        async with self.lock:
            return await self.one(
                """SELECT transfer_id, encrypted_key FROM recovery_transfers JOIN devices USING(device_id)
                   WHERE device_id=? AND telegram_id=? AND api_token=? AND recovery_transfers.expires_at>?""",
                (device, owner, token, now),
            )

    async def ack_recovery_transfer(self, owner, device, token, transfer_id):
        async with self.transaction():
            removed = await self.one(
                """DELETE FROM recovery_transfers WHERE device_id=? AND transfer_id=?
                   AND EXISTS (SELECT 1 FROM devices WHERE device_id=? AND telegram_id=? AND api_token=?)
                   RETURNING 1""", (device, transfer_id, device, owner, token),
            ) is not None
        if removed:
            async with self.lock:
                await self.connection.execute_fetchall("PRAGMA wal_checkpoint(TRUNCATE)")
        return removed

    async def expire_recovery_transfers(self, now):
        async with self.lock:
            async with self.connection.execute("DELETE FROM recovery_transfers WHERE expires_at<=?", (now,)) as cursor:
                removed = cursor.rowcount > 0
            if removed:
                await self.connection.execute_fetchall("PRAGMA wal_checkpoint(TRUNCATE)")
