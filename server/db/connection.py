import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from server.db.accounts import Accounts
from server.db.catalogs import Catalogs
from server.db.devices import Devices
from server.db.feedback import Feedback
from server.db.imports import Imports
from server.db.migrations import migrate
from server.db.payments import Payments
from server.db.profiles import Profiles
from server.db.restore_jobs import RestoreJobs
from server.db.recovery_keys import RecoveryKeys
from server.db.saves import Saves
from server.db.web_sessions import WebSessions


class Database(Accounts, Catalogs, Devices, Feedback, Imports, Payments, Profiles, RecoveryKeys, RestoreJobs, Saves, WebSessions):
    def __init__(self, connection: aiosqlite.Connection):
        self.connection = connection
        self.lock = asyncio.Lock()

    @classmethod
    async def open(cls, path: Path) -> "Database":
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(path, isolation_level=None)
        connection.row_factory = aiosqlite.Row
        try:
            await migrate(connection)
        except BaseException:
            await connection.close()
            raise
        return cls(connection)

    async def one(self, sql: str, params: tuple):
        rows = await self.connection.execute_fetchall(sql, params)
        return rows[0] if rows else None

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            try:
                async with self.connection.execute("BEGIN"):
                    pass
                yield
                await self.connection.commit()
            except BaseException:
                await self.connection.rollback()
                raise
