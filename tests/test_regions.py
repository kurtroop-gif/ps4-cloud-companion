import asyncio
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest
from aiogram import Bot
from aiogram.methods import AnswerCallbackQuery, GetFile, SendDocument, SendMessage
from aiogram.types import CallbackQuery, Chat, Document, File, Message, Update, User
from fastapi.testclient import TestClient

from server.database import Database
from server.formats.archive_safety import SaveFormatError
from server.formats.reregion import inspect_save, re_region_save
from server.main import app
from server.region_indexer import refresh_regions
from server.telegram.runtime import build_dispatcher
from tests.fixtures.saves import (
    PAYLOAD,
    ROOT,
    SOURCE,
    TARGET,
    files,
    make_sav1,
    make_sfo,
    make_zip,
)


@pytest.mark.parametrize("format", ["zip", "sav1", "decrypted-container"])
def test_convert_with_donors(format):
    original = make_zip() if format == "zip" else make_sav1()
    if format == "decrypted-container":
        original = b"PS4CS\x01" + bytes(48) + original
    donor = make_sfo(TARGET, b"Donor title")
    result = re_region_save(original, TARGET, b"donor key", donor)
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        assert archive.testzip() is None
        assert archive.read(ROOT + "sce_sys/param.sfo") == donor
        assert archive.read(ROOT + "sce_sys/keystone") == b"donor key"
        assert archive.read(ROOT + "progress/data.bin") == PAYLOAD
    assert inspect_save(io.BytesIO(result)) == TARGET


def test_patch_title_only_and_reject_unsafe_archives():
    result = re_region_save(make_zip(), TARGET)
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        assert archive.read(ROOT + "sce_sys/param.sfo") == make_sfo(TARGET)
        assert archive.read(ROOT + "sce_sys/keystone") == b"source key"
        assert archive.read(ROOT + "progress/data.bin") == PAYLOAD
    with pytest.raises(SaveFormatError, match="Donor SFO"):
        re_region_save(make_zip(), TARGET, donor_sfo_bytes=make_sfo(SOURCE))
    for invalid in (make_zip({**files(), "../escape": b"x"}), make_sav1()[:-3],
                    b"PS4CS\x01" + bytes(60), make_zip({ROOT + "sce_sys/param.sfo": make_sfo(SOURCE)})):
        with pytest.raises(SaveFormatError):
            re_region_save(invalid, TARGET)


def test_indexer_refresh_and_fallback(tmp_path, monkeypatch):
    json_path = tmp_path / "catalog.json"
    json_path.write_text(json.dumps({"titles": [
        {"title_id": "CUSA12345", "concept_id": 91, "concept_name_en": "Fixture",
         "content_id": "UP0000-CUSA12345_00-FIXTURE"},
        {"title_id": "CUSA54321", "group_id": "91", "game_name": "Fixture", "region": "EU"},
    ]}))
    tsv_path = tmp_path / "catalog.tsv"
    tsv_path.write_text("title_id\tgroup_id\tregion\tgame_name\nCUSA54321\t91\tASIA\tFixture updated\n")
    import urllib.error

    def offline(*args, **kwargs):
        raise urllib.error.URLError("offline fixture")

    monkeypatch.setattr("server.region_indexer.urlopen", offline)

    async def verify():
        db = await Database.open(tmp_path / "index.db")
        try:
            assert await refresh_regions(db, "https://example.test/titles.json") == 0
            _, fallback = await db.title_regions(SOURCE)
            assert {row["region"] for row in fallback} == {"EU", "JP"}
            assert await refresh_regions(db, str(json_path)) == 2
            assert await refresh_regions(db, str(tsv_path)) == 1
            _, rows = await db.title_regions("CUSA12345")
            assert [dict(row) for row in rows] == [
                {"title_id": "CUSA54321", "region": "ASIA", "game_name": "Fixture updated"}
            ]
        finally:
            await db.connection.close()

    asyncio.run(verify())


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path / "storage"))
    with TestClient(app) as client:
        yield client


def test_region_endpoint(api_client):
    response = api_client.get(f"/titles/{SOURCE}/regions")
    assert response.status_code == 200
    assert [(row["title_id"], row["region"]) for row in response.json()["regions"]] == [
        (TARGET, "EU"), ("CUSA00299", "JP")
    ]
    assert api_client.get("/titles/CUSA99999/regions").status_code == 404


def test_telegram_document_and_callback(api_client, monkeypatch):
    async def verify():
        bot = Bot("123456:fixture")
        dispatcher = build_dispatcher(app.state)
        calls = []
        returned = []
        archive = make_zip()

        async def make_request(bot_, method, timeout=None):
            calls.append(method)
            if isinstance(method, GetFile):
                return File(file_id=method.file_id, file_unique_id="test", file_path="test.zip")
            if isinstance(method, SendDocument):
                returned.append((method.document.filename, method.document.path.read_bytes()))
            return True

        async def stream_content(**kwargs):
            for start in range(0, len(archive), 128):
                yield archive[start:start + 128]

        monkeypatch.setattr(bot.session, "make_request", make_request)
        monkeypatch.setattr(bot.session, "stream_content", stream_content)
        user = User(id=42, is_bot=False, first_name="Fixture")
        chat = Chat(id=user.id, type="private")
        message = Message(message_id=1, date=datetime.now(timezone.utc), chat=chat, from_user=user,
                          document=Document(file_id="zip1", file_unique_id="test", file_name="save.zip"))
        try:
            await dispatcher.feed_update(bot, Update(update_id=1, message=message))
            assert isinstance(calls[-1], SendMessage)
            buttons = calls[-1].reply_markup.inline_keyboard
            assert [row[0].text for row in buttons] == [f"EU · {TARGET}", "JP · CUSA00299"]

            callback = CallbackQuery(id="query", from_user=user, chat_instance="chat",
                                     message=message, data=buttons[0][0].callback_data)
            stranger = user.model_copy(update={"id": 43})
            wrong_chat = message.model_copy(update={"chat": Chat(id=stranger.id, type="private")})
            wrong_callback = callback.model_copy(update={"from_user": stranger, "message": wrong_chat})
            await dispatcher.feed_update(bot, Update(update_id=2, callback_query=wrong_callback))
            assert isinstance(calls[-1], AnswerCallbackQuery) and calls[-1].show_alert
            assert not returned

            await dispatcher.feed_update(bot, Update(update_id=3, callback_query=callback))
            [(filename, payload)] = returned
            assert filename == f"{TARGET}.zip"
            assert inspect_save(io.BytesIO(payload)) == TARGET
            with zipfile.ZipFile(io.BytesIO(payload)) as result:
                assert result.read(ROOT + "progress/data.bin") == PAYLOAD
        finally:
            await bot.session.close()

    api_client.portal.call(verify)
