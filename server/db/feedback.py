class Feedback:
    async def reserve_feedback(self, user_id, now, interval):
        async with self.lock:
            row = await self.one(
                """INSERT INTO feedback_limits VALUES (?, ?)
                   ON CONFLICT(telegram_id) DO UPDATE SET sent_at=excluded.sent_at
                   WHERE feedback_limits.sent_at <= ? RETURNING telegram_id""",
                (user_id, now, now - interval),
            )
        return row is not None

    async def remember_feedback_message(self, admin_id, message_id, user_id):
        async with self.lock:
            await self.connection.execute(
                "INSERT OR REPLACE INTO feedback_messages VALUES (?, ?, ?)",
                (admin_id, message_id, user_id),
            )

    async def feedback_recipient(self, admin_id, message_id):
        async with self.lock:
            row = await self.one(
                "SELECT telegram_id FROM feedback_messages WHERE admin_id=? AND message_id=?",
                (admin_id, message_id),
            )
        return row["telegram_id"] if row else None
