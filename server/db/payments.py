from datetime import timedelta, UTC, datetime


class Payments:
    async def apply_stars_payment(self, user_id, charge_id, payload, amount, days, *, now=None):
        now = now if now is not None else datetime.now(UTC)
        async with self.transaction():
            await self.connection.execute(
                "INSERT INTO users(telegram_id) VALUES(?) ON CONFLICT(telegram_id) DO NOTHING",
                (user_id,),
            )
            payment = await self.one(
                """INSERT INTO payments(account_id, provider, charge_id, payload, amount, currency, days, created_at)
                   VALUES(?, 'telegram_stars', ?, ?, ?, 'XTR', ?, ?)
                   ON CONFLICT(charge_id) DO NOTHING RETURNING id""",
                (user_id, charge_id, payload, amount, days, now.isoformat()),
            )
            if payment is None:
                return False
            account = await self.one("SELECT plan, pro_expires_at FROM users WHERE telegram_id=?", (user_id,))
            expires = None
            lifetime = account["plan"] == "pro" and account["pro_expires_at"] is None
            if days and not lifetime:
                previous = account["pro_expires_at"] if account["plan"] == "pro" else None
                base = max(now, datetime.fromisoformat(previous)) if previous else now
                expires = (base + timedelta(days=days)).isoformat()
            await self.connection.execute(
                "UPDATE users SET plan='pro', pro_expires_at=? WHERE telegram_id=?", (expires, user_id),
            )
            return True
