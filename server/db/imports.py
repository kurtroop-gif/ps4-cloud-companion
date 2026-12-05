class Imports:
    async def list_imports(self, owner, *, limit):
        async with self.lock:
            rows = await self.connection.execute_fetchall(
                """SELECT imported_saves.id, imported_saves.title_id, slot AS savedata_directory,
                          subtitle, account_id, title_regions.game_name
                   FROM imported_saves LEFT JOIN title_regions USING(title_id) WHERE telegram_id=?
                   ORDER BY imported_saves.id DESC LIMIT ?""", (owner, limit),
            )
        return [dict(row) for row in rows]


    async def get_import(self, owner, package):
        if not 1 <= package < 2**63:
            return None
        async with self.lock:
            row = await self.one(
                """SELECT imported_saves.*, title_regions.game_name FROM imported_saves
                   LEFT JOIN title_regions USING(title_id) WHERE telegram_id=? AND imported_saves.id=?""",
                (owner, package),
            )
        if row is None:
            return None
        return {**dict(row), "savedata_directory": row["slot"]}

    async def import_count(self, owner):
        row = await self.one("SELECT COUNT(*) AS count FROM imported_saves WHERE telegram_id=?", (owner,))
        return row["count"]

    async def add_import(self, owner, filename, info):
        row = await self.one(
            """INSERT INTO imported_saves (telegram_id, filename, title_id, slot, subtitle, account_id)
               VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
            (owner, filename, info["title_id"], info["savedata_directory"], info["subtitle"], info["account_id"]),
        )
        return row["id"]
