ACCOUNT_QUERY = """SELECT telegram_id, plan, pro_expires_at, is_banned, display_name, username,
    (SELECT COUNT(*) FROM devices WHERE devices.telegram_id = users.telegram_id
        AND api_token IS NOT NULL) AS consoles,
    (SELECT COUNT(*) FROM saves WHERE saves.telegram_id = users.telegram_id) AS saves,
    (SELECT COUNT(DISTINCT title_id) FROM saves WHERE saves.telegram_id = users.telegram_id) AS games
    FROM users"""




class Accounts:
    async def account_plan(self, user_id):
        async with self.lock:
            return await self.one("SELECT plan, pro_expires_at FROM users WHERE telegram_id = ?", (user_id,))

    async def set_plan(self, user_id, plan):
        async with self.transaction():
            row = await self.one("UPDATE users SET plan = ?, pro_expires_at = NULL WHERE telegram_id = ? RETURNING telegram_id",
                                 (plan, user_id))
        return row is not None

    async def remember_telegram_user(self, user_id, name, username):
        async with self.lock:
            await self.connection.execute(
                """INSERT INTO users(telegram_id, display_name, username) VALUES(?, ?, ?)
                   ON CONFLICT(telegram_id) DO UPDATE SET display_name=excluded.display_name, username=excluded.username
                   WHERE users.display_name IS NOT excluded.display_name OR users.username IS NOT excluded.username""",
                (user_id, name, username),
            )

    async def is_banned(self, user_id):
        async with self.lock:
            row = await self.one("SELECT is_banned FROM users WHERE telegram_id=?", (user_id,))
        return bool(row and row["is_banned"])

    async def set_ban(self, user_id, banned):
        async with self.transaction():
            row = await self.one(
                "UPDATE users SET is_banned=? WHERE telegram_id=? RETURNING telegram_id", (int(banned), user_id),
            )
        return row is not None

    async def get_account(self, user_id):
        async with self.lock:
            return await self.one(ACCOUNT_QUERY + " WHERE telegram_id=?", (user_id,))

    async def list_accounts(self, limit, offset):
        async with self.lock:
            return await self.connection.execute_fetchall(
                ACCOUNT_QUERY + " ORDER BY telegram_id LIMIT ? OFFSET ?", (limit, offset),
            )
