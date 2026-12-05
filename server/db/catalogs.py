

class Catalogs:
    async def write_title_regions(self, rows, overwrite):
        action = """DO UPDATE SET group_id = excluded.group_id,
                   region = excluded.region, game_name = excluded.game_name""" if overwrite else "DO NOTHING"
        async with self.connection.executemany(
            "INSERT INTO title_regions VALUES (?, ?, ?, ?) ON CONFLICT(title_id) " + action, rows
        ):
            pass

    async def update_title_regions(self, rows, *, overwrite=True):
        async with self.transaction():
            await self.write_title_regions(rows, overwrite)

    async def title_regions(self, title_id):
        async with self.lock:
            source = await self.one("SELECT * FROM title_regions WHERE title_id = ?", (title_id,))
            if source is None:
                return None, []
            rows = await self.connection.execute_fetchall(
                """SELECT title_id, region, game_name FROM title_regions
                   WHERE group_id = ? AND region != ? ORDER BY region, title_id""",
                (source["group_id"], source["region"]),
            )
            return source, rows

    async def write_cheats(self, rows, overwrite):
        action = """DO UPDATE SET game_name = excluded.game_name,
                    payload_json = excluded.payload_json,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE cheats.game_name != excluded.game_name
                       OR cheats.payload_json != excluded.payload_json""" if overwrite else "DO NOTHING"
        async with self.connection.executemany(
            """INSERT INTO cheats (title_id, game_name, version, cheat_name, format, payload_json)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(title_id, version, cheat_name, format) """
            + action, rows
        ):
            pass

    async def upsert_cheats(self, rows, *, overwrite=True):
        async with self.transaction():
            await self.write_cheats(rows, overwrite)

    async def search_cheats(self, title, version, limit):
        async with self.lock:
            return await self.connection.execute_fetchall(
                """WITH requested AS (SELECT ? AS title, ? AS version),
                        related AS (
                            SELECT title_id FROM title_regions
                             WHERE group_id = (
                                SELECT group_id FROM title_regions WHERE title_id = (SELECT title FROM requested)
                             )
                        ),
                        exact AS (
                            SELECT 1 FROM cheats, requested WHERE title_id = requested.title
                              AND (requested.version IS NULL OR cheats.version = requested.version)
                              AND NOT json_extract(payload_json, '$.fixture')
                            LIMIT 1
                        )
                   SELECT c.*, r.region FROM cheats c
                   LEFT JOIN title_regions r ON r.title_id = c.title_id
                   CROSS JOIN requested
                   WHERE (c.title_id = requested.title OR c.title_id IN (SELECT title_id FROM related))
                     AND (
                        NOT EXISTS (SELECT 1 FROM exact)
                        OR (c.title_id = requested.title
                            AND (requested.version IS NULL OR c.version = requested.version)
                            AND NOT json_extract(c.payload_json, '$.fixture'))
                     )
                   ORDER BY json_extract(c.payload_json, '$.fixture'),
                            (c.title_id = requested.title AND c.version = requested.version) DESC,
                            CASE WHEN requested.version IS NULL THEN 0 ELSE
                              abs(CAST(replace(c.version, '.', '') AS INTEGER)
                                  - CAST(replace(requested.version, '.', '') AS INTEGER))
                            END,
                            (c.title_id = requested.title) DESC, c.version DESC, c.id
                   LIMIT ?""", (title, version, limit)
            )
