import hashlib
import io
import json
import struct
import zipfile

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from server.formats.sfo import resign_sfo
from tests.dashboard_helpers import feed_commands, link_console, login

TITLE = "CUSA01234"
SLOT = "Slot0"
OLD_ACCOUNT = "1122334455667788"
NEW_ACCOUNT = "8877665544332211"
KEY = bytes(range(32))
PAYLOAD = bytes(range(251)) * 300


def packaged_save(*, with_title=True):
    fields = [(b"ACCOUNT_ID", 4, bytes.fromhex(OLD_ACCOUNT)[::-1]),
              (b"SAVEDATA_DIRECTORY", 0x204, SLOT.encode() + b"\0")]
    if with_title:
        fields.append((b"TITLE_ID", 0x204, TITLE.encode() + b"\0"))
    entries, keys, values = bytearray(), bytearray(), bytearray()
    for name, kind, value in fields:
        entries.extend(struct.pack("<HHIII", len(keys), kind, len(value), len(value), len(values)))
        keys.extend(name + b"\0")
        values.extend(value)
    header = struct.pack("<4s4I", b"\0PSF", 0x101, 20 + len(entries),
                         20 + len(entries) + len(keys), len(fields))
    files = [(b"sce_sys/param.sfo", header + entries + keys + values), (b"game.dat", PAYLOAD)]
    plain = b"SAV1" + b"".join(struct.pack("<HI", len(path), len(data)) + path + data
                              for path, data in files) + b"\0\0"
    iv = bytes(range(16))
    cipher = Cipher(algorithms.AES(KEY), modes.CTR(iv)).encryptor().update(plain)
    return b"PS4CS\x01" + iv + hashlib.sha256(cipher).digest() + cipher


def register(client, headers, profile, account):
    response = client.post("/devices/profiles", headers=headers, json=[{
        "ps4_user_id": profile, "ps4_user_name": f"Profile {profile}", "account_id": account,
    }])
    assert response.status_code == 204


def upload(client, headers, *, with_title=True, corrupt=False):
    body = packaged_save(with_title=with_title)
    if corrupt:
        body = body[:-1] + bytes([body[-1] ^ 1])
    response = client.post("/saves/upload", headers=headers, content=body, params={
        "title_id": TITLE, "game_name": TITLE,
        "metadata": json.dumps({"ps4_user_id": 1, "ps4_user_name": "Original", "dir_name": SLOT}),
    })
    assert response.status_code == 201
    return response.json()["id"]


def unpack_encrypted(container):
    ciphertext = container[54:]
    assert container.startswith(b"PS4CS\x01")
    assert container[22:54] == hashlib.sha256(ciphertext).digest()
    source = io.BytesIO(Cipher(algorithms.AES(KEY), modes.CTR(container[6:22])).decryptor().update(ciphertext))
    assert source.read(4) == b"SAV1"
    files = {}
    while size := int.from_bytes(source.read(2), "little"):
        length = int.from_bytes(source.read(4), "little")
        name = source.read(size).decode()
        files[name] = source.read(length)
    assert not source.read()
    return files


@pytest.mark.parametrize("with_title", [True, False])
def test_recover_detached_save_on_new_console(client, monkeypatch, with_title):
    old = link_console(client, 7)
    register(client, old, 1, OLD_ACCOUNT)
    save = upload(client, old, with_title=with_title)
    login(client, 7)
    [source] = client.get("/dashboard/api/library").json()["consoles"]
    new = link_console(client, 7)
    register(client, new, 2, NEW_ACCOUNT)
    outsider = link_console(client, 8)
    register(client, outsider, 3, NEW_ACCOUNT)
    assert client.delete(f"/dashboard/api/consoles/{source['id']}").status_code == 204

    library = client.get("/dashboard/api/library").json()
    detached = next(branch for branch in library["libraries"] if branch["id"] == source["id"])
    assert detached["profiles"][0]["games"][0]["title_id"] == TITLE
    versions = client.get(f"/dashboard/api/games/{TITLE}/saves", params={
        "console_id": source["id"], "ps4_user_id": 1,
    }).json()["saves"]
    assert [row["id"] for row in versions] == [save] and versions[0]["encrypted"]
    [reply] = client.portal.call(feed_commands, monkeypatch, [(7, "/saves")])
    assert any("игр: 1, сейвов: 1" in button.text
               for row in reply.reply_markup.inline_keyboard for button in row)

    options = client.get("/dashboard/api/recovery").json()
    [profile] = options["targets"]
    assert profile["name"] == "Profile 2" and "save_key" in options["kit"]
    endpoint = f"/dashboard/api/saves/{save}/recover"
    params = {"profile": profile["id"], "action": "queue"}
    assert client.post(endpoint, params=params).status_code == 409
    wrong = client.post(endpoint, params=params, content="0" * 64)
    assert wrong.status_code == 400 and "0" * 64 not in wrong.text

    download = client.post(endpoint, params={**params, "action": "download"}, content=KEY.hex())
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        sfo = archive.read("sce_sys/param.sfo")
        assert resign_sfo(sfo, cloud_title=TITLE)["account_id"] == NEW_ACCOUNT
        assert archive.read("game.dat") == PAYLOAD

    queued = client.post(endpoint, params=params, content=KEY.hex())
    assert queued.status_code == 200
    assert f"Запустите на PS4 целевую игру ({TITLE})" in queued.json()["message"]
    job_id = queued.json()["id"]
    pending = client.get("/sync/restore/pending", headers=new, params={"title_id": TITLE, "ps4_user_id": 2})
    assert pending.json() == {"id": job_id, "slot": SLOT, "save_id": save, "account_id": NEW_ACCOUNT}
    package = f"/sync/restore/{job_id}/package"
    assert client.get(package, headers=outsider).status_code == 404
    assert client.get(package, headers=old).status_code == 401
    encrypted = client.get(package, headers=new).content
    assert encrypted[6:22] != packaged_save()[6:22]
    files = unpack_encrypted(encrypted)
    assert resign_sfo(files["sce_sys/param.sfo"], cloud_title=TITLE)["account_id"] == NEW_ACCOUNT
    assert files["game.dat"] == PAYLOAD
    assert client.post(f"/sync/restore/{job_id}/ack?success=true", headers=new).status_code == 204
    assert client.get(package, headers=new).status_code == 404


def test_same_account_recovery_without_key_and_corruption_rejection(client):
    old = link_console(client, 7)
    new = link_console(client, 7)
    register(client, old, 1, OLD_ACCOUNT)
    register(client, new, 2, OLD_ACCOUNT)
    save = upload(client, old)
    corrupt = upload(client, old, corrupt=True)
    login(client, 7)
    profile = next(row for row in client.get("/dashboard/api/recovery").json()["targets"]
                   if row["name"] == "Profile 2")
    params = {"profile": profile["id"], "action": "queue"}
    assert client.post(f"/dashboard/api/saves/{corrupt}/recover", params=params, content=KEY.hex()).status_code == 400
    result = client.post(f"/dashboard/api/saves/{save}/recover", params=params)
    assert result.status_code == 200
    assert client.get(f"/sync/restore/{result.json()['id']}/package", headers=new).content == packaged_save()


def test_telegram_deletes_key_reply_before_queueing(client, monkeypatch):
    from datetime import datetime, timezone

    from aiogram import Bot
    from aiogram.methods import DeleteMessage, SendMessage
    from aiogram.types import CallbackQuery, Chat, ForceReply, Message, Update, User

    from server.main import app
    from server.telegram.runtime import build_dispatcher

    owner = 7
    old, new = link_console(client, owner), link_console(client, owner)
    register(client, old, 1, OLD_ACCOUNT)
    register(client, new, 2, NEW_ACCOUNT)
    save = upload(client, old)
    login(client, owner)
    profile = next(row for row in client.get("/dashboard/api/recovery").json()["targets"]
                   if row["name"] == "Profile 2")

    async def exercise():
        bot = Bot("123456:fixture")
        calls = []
        user = User(id=owner, is_bot=False, first_name="Fixture")
        chat = Chat(id=owner, type="private")
        now = datetime.now(timezone.utc)
        prompt = Message(message_id=100, date=now, chat=chat, text="Recovery prompt")

        async def record(bot_, method, timeout=None):
            calls.append(method)
            if isinstance(method, SendMessage) and isinstance(method.reply_markup, ForceReply):
                return prompt
            return True

        monkeypatch.setattr(bot.session, "make_request", record)
        dispatcher = build_dispatcher(app.state)
        try:
            message = Message(message_id=1, date=now, chat=chat, text="Recovery")
            selection = CallbackQuery(id="selection", from_user=user, chat_instance="fixture",
                                      message=message, data=f"recovery:q:{save}:{profile['id']}")
            await dispatcher.feed_update(bot, Update(update_id=1, callback_query=selection))
            assert any(isinstance(getattr(call, "reply_markup", None), ForceReply) for call in calls)
            calls.clear()
            reply = Message(message_id=2, date=now, chat=chat, from_user=user,
                            reply_to_message=prompt, text=KEY.hex())
            await dispatcher.feed_update(bot, Update(update_id=2, message=reply))
            assert isinstance(calls[0], DeleteMessage) and calls[0].message_id == 2
            assert isinstance(calls[1], SendMessage) and "поставлен в очередь" in calls[1].text
            assert f"Запустите на PS4 целевую игру ({TITLE})" in calls[1].text
            assert all(KEY.hex() not in getattr(call, "text", "") for call in calls)
        finally:
            await bot.session.close()

    client.portal.call(exercise)
    pending = client.get("/sync/restore/pending", headers=new, params={"title_id": TITLE, "ps4_user_id": 2})
    assert pending.json()["save_id"] == save
