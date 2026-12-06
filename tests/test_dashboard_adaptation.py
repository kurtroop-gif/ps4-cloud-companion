import io
import zipfile
from datetime import datetime, timezone

import pytest
from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from server.main import app
from server.telegram.runtime import build_dispatcher
from tests.dashboard_helpers import link_console, login
from tests.fixtures.saves import SOURCE, TARGET, make_zip


def test_dashboard_converts_and_downloads_zip(client):
    login(client, 42)
    response = client.post("/dashboard/api/convert", params={"source_title": SOURCE, "target": TARGET},
                           content=make_zip(), headers={"Content-Type": "application/octet-stream"})
    assert response.status_code == 200
    assert f"{TARGET}.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert TARGET.encode() in archive.read("save/sce_sys/param.sfo")



def test_resign_and_scoped_restore_queue(client, monkeypatch):
    import struct

    from server.formats.sfo import resign_sfo
    from tests.test_recovery import KEY, unpack_encrypted

    notifications = []

    class BotStub:
        async def send_message(self, owner, text, **kwargs):
            notifications.append((owner, text))

    monkeypatch.setattr(app.state, "restore_notification_bot", BotStub(), raising=False)

    def make_account_sfo():
        fields = [(b"TITLE_ID", 0x204, SOURCE.encode() + b"\0"),
                  (b"ACCOUNT_ID", 4, struct.pack("<Q", 0x8899AABBCCDDEEFF)),
                  (b"SAVEDATA_DIRECTORY", 0x204, b"Slot.0\0"),
                  (b"SUBTITLE", 0x204, "Глава".encode() + b"\0")]
        entries, keys, values = bytearray(), bytearray(), bytearray()
        for name, kind, value in fields:
            entries.extend(struct.pack("<HHIII", len(keys), kind, len(value), len(value), len(values)))
            keys.extend(name + b"\0")
            values.extend(value)
        key_offset = 20 + len(entries)
        return (struct.pack("<4s4I", b"\0PSF", 0x101, key_offset, key_offset + len(keys), len(fields))
                + entries + keys + values)

    archive = make_zip({"Slot.0/sce_sys/param.sfo": make_account_sfo(), "Slot.0/data": b"payload"})
    headers = link_console(client, 42)
    other = link_console(client, 43)
    account = "0123456789abcdef"
    assert client.post("/devices/profiles", headers=headers, json=[
        {"ps4_user_id": 7, "ps4_user_name": "IMBA", "account_id": account},
    ]).status_code == 204
    login(client, 42)
    console, = client.get("/dashboard/api/library").json()["consoles"]
    form = {"console": console["id"], "profile": 7}
    inspect = client.post("/dashboard/api/resign", params={"action": "inspect"}, content=archive)
    assert inspect.json() == {"title_id": SOURCE, "account_id": "8899aabbccddeeff",
                              "savedata_directory": "Slot.0", "subtitle": "Глава"}
    download = client.post("/dashboard/api/resign", params={**form, "action": "download"}, content=archive)
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as result:
        assert resign_sfo(result.read("Slot.0/sce_sys/param.sfo"))["account_id"] == account
        assert result.read("Slot.0/data") == b"payload"

    queue_params = {**form, "action": "queue", "target": TARGET}
    assert client.post("/dashboard/api/resign", params=queue_params, content=archive).status_code == 400
    assert client.post("/dashboard/api/resign", params=queue_params, content=archive,
                       headers={"X-Save-Key": "z" * 64}).status_code == 400
    queued = client.post("/dashboard/api/resign", params=queue_params, content=archive,
                         headers={"X-Save-Key": KEY.hex()})
    assert queued.status_code == 200, queued.text
    assert "слот Slot.0" in queued.json()["message"]
    assert f"1. Запустите на PS4 целевую игру ({TARGET})." in queued.json()["message"]
    assert "2. Подождите" in queued.json()["message"] and "CE-33108-5" in queued.json()["message"]
    assert "3. После уведомления полностью закройте игру" in queued.json()["message"]
    job_id = queued.json()["id"]
    pending = "/sync/restore/pending"
    selector = {"title_id": TARGET, "ps4_user_id": 7}
    assert client.get(pending, headers=other, params=selector).status_code == 204
    assert client.get(pending, headers=headers, params={**selector, "ps4_user_id": 8}).status_code == 204
    assert client.get(pending, headers=headers, params=selector).json() == {
        "id": job_id, "slot": "Slot.0", "save_id": job_id, "account_id": account,
    }
    unfiltered = {"ps4_user_id": 7}
    assert client.get(pending, headers=other, params=unfiltered).status_code == 204
    assert client.get(pending, headers=headers, params={"ps4_user_id": 8}).status_code == 204
    running_title = {**unfiltered, "title_id": SOURCE}
    assert client.get(pending, headers=headers, params=running_title).status_code == 204
    next_title = client.post("/dashboard/api/resign", params={**form, "action": "queue"},
                             content=archive, headers={"X-Save-Key": KEY.hex()})
    assert next_title.status_code == 200
    next_id = next_title.json()["id"]
    assert client.get(pending, headers=headers, params=running_title).json()["id"] == next_id
    assert client.get(pending, headers=headers, params=unfiltered).json() == {
        "id": job_id, "slot": "Slot.0", "save_id": job_id, "account_id": account, "title_id": TARGET,
    }
    path = f"/sync/restore/{job_id}"
    assert client.get(path + "/package", headers=other).status_code == 404
    sealed = client.get(path + "/package", headers=headers).content
    files_in_queue = unpack_encrypted(sealed)
    assert files_in_queue["data"] == b"payload"
    assert resign_sfo(files_in_queue["sce_sys/param.sfo"]) == {
        "title_id": TARGET, "account_id": account, "savedata_directory": "Slot.0", "subtitle": "Глава",
    }
    result = client.post("/dashboard/api/resign", params={**form, "action": "download"}, content=archive)
    assert result.status_code == 200
    with zipfile.ZipFile(io.BytesIO(result.content)) as signed:
        assert signed.read("Slot.0/data") == b"payload"
        changed = signed.read("Slot.0/sce_sys/param.sfo")
        assert resign_sfo(changed)["account_id"] == account
        assert len(changed) == len(make_account_sfo()) and changed[:20] == make_account_sfo()[:20]
    assert client.post(path + "/ack?success=true", headers=headers).status_code == 204
    assert notifications == [(42, "✅ Сейв записан на PS4! Если игра сейчас открыта — закройте её и запустите заново, "
                              "чтобы слот появился в меню загрузки.\nСлот: Slot.0.")]
    remaining = client.get(pending, headers=headers, params=unfiltered).json()
    assert remaining["id"] == next_id and remaining["title_id"] == SOURCE
    assert client.post(f"/sync/restore/{next_id}/ack?success=false", headers=headers).status_code == 204
    second = client.post("/dashboard/api/resign", params=queue_params, content=archive,
                         headers={"X-Save-Key": KEY.hex()})
    assert second.status_code == 200
    again = client.get(f"/sync/restore/{second.json()['id']}/package", headers=headers).content
    assert sealed[6:22] != again[6:22]
    assert client.post(f"/sync/restore/{second.json()['id']}/ack?success=false", headers=headers).status_code == 204
    assert client.get(pending, headers=headers, params=selector).status_code == 204
    assert client.get(path + "/package", headers=headers).status_code == 404
    files = [("files", ("param.sfo", make_account_sfo())), ("files", ("profile", b"payload")),
             ("files", ("sce_sys/keystone", b"keystone" + b"\0" * 88))]
    packed = client.post("/dashboard/api/resign", params={**form, "action": "download"}, files=files)
    assert packed.status_code == 200, packed.text
    with zipfile.ZipFile(io.BytesIO(packed.content)) as signed:
        assert set(signed.namelist()) == {"sce_sys/param.sfo", "sce_sys/keystone", "profile"}
        assert resign_sfo(signed.read("sce_sys/param.sfo"))["account_id"] == account
        assert signed.read("profile") == b"payload"
    duplicate = files + [("files", ("sce_sys/param.sfo", make_account_sfo()))]
    assert client.post("/dashboard/api/resign", params={"action": "inspect"}, files=duplicate).status_code == 400



def test_http_restore_requires_local_opt_in(client, monkeypatch):
    from dataclasses import replace

    headers = link_console(client, 42)
    params = {"title_id": SOURCE, "ps4_user_id": 1}
    url = "http://192.168.44.10:8010/sync/restore/pending"
    transport = client._transport
    monkeypatch.setattr(transport, "client", ("192.168.44.20", 49152))
    assert client.get(url, headers=headers, params=params).status_code == 403
    monkeypatch.setattr(app.state, "settings", replace(app.state.settings, allow_http_restore=True))
    assert client.get(url, headers=headers, params=params).status_code == 204
    assert client.get(url.replace("192.168.44.10", "public.example"), headers=headers, params=params).status_code == 403
    monkeypatch.setattr(transport, "client", ("203.0.113.7", 49152))
    assert client.get(url, headers=headers, params=params).status_code == 403



@pytest.mark.parametrize("mode", ["files", "album", "zip"])
def test_telegram_adapt_import(client, monkeypatch, mode):
    import struct

    from aiogram.methods import AnswerCallbackQuery, DeleteMessage, SendDocument, SendMessage
    from aiogram.types import CallbackQuery, Document

    from server.formats.sfo import resign_sfo
    from tests.test_recovery import KEY, unpack_encrypted

    headers = link_console(client, 42)
    account = "0123456789abcdef"
    profiles = [{"ps4_user_id": 7, "ps4_user_name": "IMBA", "account_id": account},
                {"ps4_user_id": 8, "ps4_user_name": "Marusya"}]
    assert client.post("/devices/profiles", headers=headers, json=profiles).status_code == 204

    entries, keys, values = bytearray(), bytearray(), bytearray()
    for key, kind, value in [
        (b"TITLE_ID", 0x204, b"CUSA13612\0"),
        (b"ACCOUNT_ID", 4, bytes(8)),
        (b"SAVEDATA_DIRECTORY", 0x204, b"BLOODMONEY0\0"),
        (b"SUBTITLE", 0x204, b"<script>alert(1)</script>\0" if mode == "files" else b"BuKToP\0"),
    ]:
        entries.extend(struct.pack("<HHIII", len(keys), kind, len(value), len(value), len(values)))
        keys.extend(key + b"\0")
        values.extend(value)
    start = 20 + len(entries)
    files = {"param.sfo": struct.pack("<4s4I", b"\0PSF", 0x101, start, start + len(keys), 4)
                          + entries + keys + values,
             "profile": b"game payload", "keystone": b"keystone" + bytes(88),
             "sce_icon0png1": bytes(128)}
    if mode == "zip":
        files["fixture.zip"] = make_zip({name if name == "profile" else "sce_sys/" + name: payload
                                         for name, payload in files.items()})

    async def exercise():
        import asyncio
        bot = Bot("123456:fixture")
        dispatcher = build_dispatcher(app.state)
        calls = []
        documents = []

        async def record(bot_, method, timeout=None):
            calls.append(method)
            if isinstance(method, SendDocument):
                documents.append((method.document.filename, method.document.path.read_bytes()))
            if isinstance(method, SendMessage):
                return Message(message_id=100 + len(calls), date=clock, chat=chat, from_user=user,
                               text=method.text)
            return True

        async def download(file_id, *, destination, seek):
            assert not seek
            destination.write(files[file_id])
            destination.flush()
            return destination

        monkeypatch.setattr(bot.session, "make_request", record)
        monkeypatch.setattr(bot, "download", download)
        monkeypatch.setattr("server.telegram.handlers.adapt.ALBUM_DELAY", 0.02)
        user = User(id=42, is_bot=False, first_name="Fixture")
        chat = Chat(id=42, type="private")
        clock = datetime.now(timezone.utc)
        serial = 0

        async def message(**payload):
            nonlocal serial
            serial += 1
            msg = Message(message_id=serial, date=clock, chat=chat, from_user=user, **payload)
            await dispatcher.feed_update(bot, Update(update_id=serial, message=msg))

        async def click(data):
            nonlocal serial
            serial += 1
            msg = Message(message_id=serial, date=clock, chat=chat, from_user=user, text="fixture")
            callback = CallbackQuery(id=str(serial), from_user=user, chat_instance="fixture", message=msg, data=data)
            await dispatcher.feed_update(bot, Update(update_id=serial, callback_query=callback))

        try:
            await message(text="/adapt")
            selected = ["fixture.zip"] if mode == "zip" else files
            for name in selected:
                await message(document=Document(file_id=name, file_unique_id=name, file_name=name,
                                                file_size=len(files[name])), media_group_id="album" if mode == "album" else None)
            if mode == "album":
                for _ in range(100):
                    if any(isinstance(call, SendMessage) and "BLOODMONEY0" in call.text for call in calls):
                        break
                    await asyncio.sleep(.02)
            elif mode == "files":
                await click("adapt:done")
            assert any(isinstance(call, SendMessage) and "BLOODMONEY0" in call.text for call in calls)
            card = next(call for call in calls if isinstance(call, SendMessage) and "BLOODMONEY0" in call.text)
            if mode == "files":
                assert "<script>alert(1)</script>" in card.text and card.parse_mode is None
            actions = [button for line in card.reply_markup.inline_keyboard for button in line]
            await click(next(button.callback_data for button in actions if "Marusya" in button.text))
            assert isinstance(calls[-1], AnswerCallbackQuery) and "на 10 секунд" in calls[-1].text
            await click(next(button.callback_data for button in actions if "IMBA" in button.text))
            await click(calls[-1].reply_markup.inline_keyboard[0][0].callback_data)
            choices = [row[0] for row in calls[-1].reply_markup.inline_keyboard]
            await click(next(button.callback_data for button in choices if "ZIP" in button.text))
            filename, payload = documents[0]
            assert filename == "CUSA13612_BLOODMONEY0_IMBA.zip"
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                assert resign_sfo(archive.read("sce_sys/param.sfo"))["account_id"] == account
                assert archive.read("profile") == files["profile"]
                assert archive.read("sce_sys/keystone") == files["keystone"]
                assert archive.read("sce_sys/sce_icon0png1") == files["sce_icon0png1"]
            assert "Apollo Save Tool" in calls[-1].text and "USB" in calls[-1].text
            await click(next(button.callback_data for button in choices if "PS4" in button.text))
            [manual] = calls[-1].reply_markup.inline_keyboard
            await click(manual[0].callback_data)
            reply = Message(message_id=100 + len(calls), date=clock, chat=chat, from_user=user, text="Ключ")
            before = len(calls)
            await message(text=KEY.hex(), reply_to_message=reply)
            assert isinstance(calls[before], DeleteMessage)
            assert "📲 Сейв поставлен" in calls[-1].text and "BLOODMONEY0" in calls[-1].text
            assert "1. Запустите на PS4 целевую игру (CUSA13612)." in calls[-1].text
            assert all(KEY.hex() not in (getattr(call, "text", "") or "") for call in calls)
        finally:
            await bot.session.close()

    client.portal.call(exercise)
    pending = client.get("/sync/restore/pending", headers=headers,
                         params={"title_id": "CUSA13612", "ps4_user_id": 7}).json()
    sealed = client.get(f"/sync/restore/{pending['id']}/package", headers=headers).content
    assert unpack_encrypted(sealed)["profile"] == b"game payload"
    login(client, 42)
    data = client.get("/dashboard/api/imports").json()
    [package] = data["imports"]
    profile = next(row for row in data["targets"] if row["name"] == "IMBA")
    url = f"/dashboard/api/imports/{package['id']}/adapt?profile={profile['id']}"
    assert client.post(url).status_code == 200
    login(client, 99)
    assert client.get("/dashboard/api/imports").json()["imports"] == []
    assert client.post(url).status_code == 404


def test_dashboard_import_uses_only_confirmed_target_recovery_key(client, monkeypatch):
    from tests.test_recovery import KEY, NEW_ACCOUNT, packaged_save, register, unpack_encrypted
    from tests.test_recovery_keys import OPTIONS, UPLOAD, device_ref, enable_secret

    enable_secret(monkeypatch)
    original = link_console(client, 42)
    original_ref = device_ref(client, 42)
    assert client.post(f"{OPTIONS}/devices/{original_ref}/enable").status_code == 204
    assert client.post(UPLOAD, headers=original, content="f" * 64).status_code == 204

    target = link_console(client, 42)
    register(client, target, 7, NEW_ACCOUNT)
    profile = client.get("/dashboard/api/imports").json()["targets"][0]
    key_options = "/dashboard/api/adaptation/key-options"
    assert client.get(key_options, params={"target": profile["id"]}).json() == {"has_stored_key": False}

    donor = unpack_encrypted(packaged_save())
    save = make_zip({"sce_sys/param.sfo": donor["sce_sys/param.sfo"], "data": b"import"})
    imported = client.post("/dashboard/api/imports", content=save)
    assert imported.status_code == 201, imported.text
    endpoint = f"/dashboard/api/imports/{imported.json()['id']}/adapt"
    params = {"profile": profile["id"], "action": "queue"}
    consent = {"X-Use-Recovery-Kit": "1"}
    assert client.post(endpoint, params=params, headers=consent).status_code == 404

    target_ref = next(row["id"] for row in client.get(OPTIONS).json()["devices"] if row["id"] != original_ref)
    assert client.post(f"{OPTIONS}/devices/{target_ref}/enable").status_code == 204
    assert client.post(UPLOAD, headers=target, content=KEY.hex()).status_code == 204
    assert client.get(key_options, params={"target": profile["id"]}).json() == {"has_stored_key": True}
    assert client.post(endpoint, params=params).status_code == 400
    assert client.post(endpoint, params=params, headers={**consent, "X-Save-Key": KEY.hex()}).status_code == 400
    queued = client.post(endpoint, params=params, headers=consent)
    assert queued.status_code == 200, queued.text
    path = f"/sync/restore/{queued.json()['id']}/package"
    assert client.get(path, headers=original).status_code == 404
    sealed = client.get(path, headers=target)
    assert unpack_encrypted(sealed.content)["data"] == b"import"
    assert client.post(endpoint, params=params, headers=consent).status_code == 409
