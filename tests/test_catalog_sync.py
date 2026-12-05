import asyncio
import json
import zipfile

from server.main import app
from server.services.catalog_sync import SyncWorker
from tests.dashboard_helpers import feed_commands
from tests.fixtures.saves import SOURCE


def test_sync_admin_and_catalog_rollback(client, monkeypatch):
    regions_url = "https://example.test/regions"
    cheats_url = "https://example.test/cheats"
    downloads = {"fail": False, "name": "Initial"}
    completed = []

    def fetch(url, destination, limit):
        if url == regions_url:
            destination.write_text(json.dumps([{
                "title_id": SOURCE, "region": "US", "group_id": "bloodborne-standard",
                "game_name": downloads["name"],
            }]))
        elif downloads["fail"]:
            raise OSError("fixture offline")
        else:
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("repo/json/CUSA00900_01.04.json", json.dumps({
                    "name": "Fixture", "id": SOURCE, "version": "01.04", "process": "fixture.bin",
                    "mods": [{"name": "Fixture", "memory": [{"offset": "10", "on": "90", "off": "CC"}]}],
                }))

    monkeypatch.setattr("server.services.catalog_sync.download", fetch)

    async def verify():
        worker = SyncWorker(app.state.db, regions_url, cheats_url, interval=0.2)
        monkeypatch.setattr(app.state, "sync_worker", worker)
        event = asyncio.Event()
        actual_sync = worker.sync_once

        async def observe():
            try:
                await actual_sync()
            finally:
                completed.append(True)
                event.set()

        monkeypatch.setattr(worker, "sync_once", observe)
        task = asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(event.wait(), 2)
            assert await app.state.db.search_cheats(SOURCE, "01.04", 10)
            event.clear()
            downloads.update(fail=True, name="Uncommitted")
            [reply] = await feed_commands(monkeypatch, [(99, "/sync"), (42, "/sync")])
            assert "запущено" in reply.text
            await asyncio.wait_for(event.wait(), 2)
            source, _ = await app.state.db.title_regions(SOURCE)
            assert source["game_name"] == "Initial"
            [cheat] = await app.state.db.search_cheats(SOURCE, "01.04", 10)
            assert cheat["cheat_name"] == "Fixture"
            event.clear()
            downloads.update(fail=False, name="Scheduled")
            await asyncio.wait_for(event.wait(), 2)
            source, _ = await app.state.db.title_regions(SOURCE)
            assert source["game_name"] == "Scheduled"
            assert len(completed) >= 3
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    client.portal.call(verify)
