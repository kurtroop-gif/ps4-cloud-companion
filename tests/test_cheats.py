import asyncio

from fastapi.testclient import TestClient

from server.cheat_indexer import import_directory
from server.database import Database
from server.main import app
from server.services.aob import build_signature

US = "CUSA00900"
EU = "CUSA00207"


def test_x86_masks_and_shift():
    before = bytes.fromhex("55 48 89 E5 E8 11 22 33 44 48 8D 05 33 22 11 00 C3")
    after = bytes.fromhex("55 48 89 E5 E8 99 88 77 66 48 8D 05 44 55 66 77 C3")
    signature = build_signature(bytes.fromhex("909090"), bytes.fromhex("4889E5"), before, 1)
    assert signature["pattern"] == "55 48 89 E5 E8 ?? ?? ?? ?? 48 8D 05 ?? ?? ?? ?? C3"
    pattern = signature["pattern"].split()
    target = b"\xCC" * 159 + after
    matches = [
        i + signature["patch_offset"] for i in range(len(target) - len(pattern) + 1)
        if all(token == "??" or target[i + j] == int(token, 16) for j, token in enumerate(pattern))
    ]
    assert matches == [32 + 128]


def test_cheat_import_and_search(tmp_path, monkeypatch):
    repo = tmp_path / "cheats"
    repo.mkdir()
    (repo / "fixture.json").write_text('''{
      "id":"CUSA00900","name":"Fixture","version":"01.00","process":"eboot.bin",
      "mods":[{"name":"Synthetic","type":"checkbox","memory":[
        {"offset":"20","on":"909090","off":"4889E5",
         "sample":"554889E5E811223344488D0533221100C3","patch_offset":1}
      ]}]
    }''')
    (repo / "fixture.shn").write_bytes(b'''<Trainer Cusa="CUSA00207" Game="Fixture" Version="01.03" Process="eboot.bin">
      <Cheat Text="Short write"><Cheatline><Offset>80</Offset><Section>0</Section>
        <ValueOn>90-90</ValueOn><ValueOff>66-90</ValueOff>
      </Cheatline></Cheat>
    </Trainer>''' + b"\x0e" * 14)
    db_path = tmp_path / "db.sqlite"

    async def import_twice():
        db = await Database.open(db_path)
        try:
            assert await import_directory(db, repo) == 2
            assert await import_directory(db, repo) == 2
        finally:
            await db.connection.close()

    asyncio.run(import_twice())
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path / "storage"))
    monkeypatch.setenv("BOT_TOKEN", "")
    with TestClient(app) as client:
        endpoint = "/cheats/search"
        found = client.get(endpoint, params={"title_id": EU, "version": "01.04"}).json()["cheats"]
        real = [entry for entry in found if not entry["payload"]["fixture"]]
        assert [(row["version"], row["region"], row["status"]) for row in real] == [
            ("01.03", "EU", "aob_candidate"), ("01.00", "US", "aob_candidate")
        ]
        assert real[0]["format"] == "shn" and not real[0]["portable"]
        assert real[1]["portable"] and real[1]["payload"]["memory"][0]["signature"]["patch_offset"] == 1
        exact = client.get(endpoint, params={"title_id": US, "version": "01.00"}).json()["cheats"]
        assert [entry["status"] for entry in exact] == ["ready"]
        assert client.get(endpoint, params={"title_id": US, "version": "1.0"}).status_code == 400
