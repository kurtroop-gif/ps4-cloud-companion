

class WebSessions:
    async def store_web_link(self, digest, user_id, now, expires):
        async with self.transaction():
            await self.connection.execute("INSERT OR IGNORE INTO users (telegram_id) VALUES (?)", (user_id,))
            async with self.connection.execute(
                "DELETE FROM web_tokens WHERE expires_at <= ? OR (telegram_id = ? AND kind = 'link')",
                (now, user_id),
            ):
                pass
            async with self.connection.execute(
                "INSERT INTO web_tokens VALUES (?, ?, 'link', ?)", (digest, user_id, expires)
            ):
                pass

    async def exchange_web_link(self, link, session, now, expires):
        async with self.transaction():
            row = await self.one(
                """DELETE FROM web_tokens WHERE digest = ? AND kind = 'link' AND expires_at > ?
                   RETURNING telegram_id""", (link, now)
            )
            if row:
                async with self.connection.execute(
                    "INSERT INTO web_tokens VALUES (?, ?, 'session', ?)", (session, row["telegram_id"], expires)
                ):
                    pass
        return row["telegram_id"] if row else None

    async def web_user(self, digest, now):
        async with self.lock:
            row = await self.one(
                "SELECT telegram_id FROM web_tokens WHERE digest = ? AND kind = 'session' AND expires_at > ?",
                (digest, now),
            )
        return row["telegram_id"] if row else None

    async def delete_web_session(self, digest):
        async with self.lock:
            async with self.connection.execute(
                "DELETE FROM web_tokens WHERE digest = ? AND kind = 'session'", (digest,)
            ):
                pass
