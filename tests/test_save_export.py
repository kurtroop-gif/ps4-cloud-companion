import io
import zipfile
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.methods import DeleteMessage, SendDocument, SendMessage
from aiogram.types import CallbackQuery, Chat, ForceReply, Message, Update, User

from server.main import app
from server.telegram.runtime import build_dispatcher
from tests.dashboard_helpers import find_save_button, link_console, login
from tests.test_recovery import KEY, TITLE, packaged_save, unpack_encrypted, upload
from tests.test_recovery_keys import OPTIONS, UPLOAD, device_ref, enable_secret


def assert_clean_zip(content, *, with_title=True):
    expected = unpack_encrypted(packaged_save(with_title=with_title))
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.namelist() == list(expected)
        assert {name: archive.read(name) for name in archive.namelist()} == expected


def test_manual_export_and_safe_headers(client):
    device = link_console(client, 7)
    save_id = upload(client, device, with_title=False)
    response = client.post(f"/saves/{save_id}/clean-zip", headers=device, content=KEY.hex())
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == f'attachment; filename="{TITLE}_{save_id}_clean.zip"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in response.headers["cache-control"]
    assert_clean_zip(response.content, with_title=False)


def test_reject_wrong_key_broken_container_and_wrong_owner(client):
    device = link_console(client, 7)
    outsider = link_console(client, 8)
    save_id, corrupt_id = upload(client, device), upload(client, device, corrupt=True)
    path = f"/saves/{save_id}/clean-zip"
    wrong_key = "0" * 64
    wrong = client.post(path, headers=device, content=wrong_key)
    assert wrong.status_code == 400 and wrong_key not in wrong.text
    assert client.post(f"/saves/{corrupt_id}/clean-zip", headers=device, content=KEY.hex()).status_code == 400
    assert client.post(path, headers=outsider, content=KEY.hex()).status_code == 404
    login(client, 8)
    web_path = "/dashboard/api" + path
    assert client.get(web_path).status_code == 404
    assert client.post(web_path, content=KEY.hex()).status_code == 404
    assert client.post(web_path, params={"use_stored": True}).status_code == 404


def test_dashboard_requires_explicit_cloud_key_choice(client, monkeypatch):
    enable_secret(monkeypatch)
    device = link_console(client, 7)
    save_id = upload(client, device)
    reference = device_ref(client, 7)
    recovery = f"{OPTIONS}/devices/{reference}"
    path = f"/dashboard/api/saves/{save_id}/clean-zip"
    assert client.get(path).json() == {"has_stored_key": False}
    assert client.post(recovery + "/enable").status_code == 204
    assert client.post(UPLOAD, headers=device, content=KEY.hex()).status_code == 204
    assert client.get(path).json() == {"has_stored_key": True}
    assert client.post(path).status_code == 400
    params = {"use_stored": True}
    assert client.post(path, params=params, content=KEY.hex()).status_code == 400
    assert client.post(path, params=params, headers={"Origin": "https://outside.test"}).status_code == 403
    response = client.post(path, params=params)
    assert response.status_code == 200
    assert_clean_zip(response.content)
    assert client.post(f"/saves/{save_id}/clean-zip", params=params, headers=device).status_code == 400
    assert client.delete(recovery + "/key").status_code == 204
    assert client.post(path, params=params).status_code == 404


def test_telegram_deletes_key_before_sending_zip(client, monkeypatch):
    owner = 7
    device = link_console(client, owner)
    save_id = upload(client, device)

    async def exercise():
        now = datetime.now(timezone.utc)
        chat = Chat(id=owner, type="private")
        user = User(id=owner, is_bot=False, first_name="Fixture")
        prompt = Message(message_id=100, date=now, chat=chat, text="Ключ")
        card = Message(message_id=1, date=now, chat=chat, text="Версия")
        calls = []
        bot = Bot("123456:fixture")
        dispatcher = build_dispatcher(app.state)

        async def record(bot_, method, timeout=None):
            calls.append(method)
            if isinstance(method, SendMessage) and isinstance(method.reply_markup, ForceReply):
                return prompt
            if isinstance(method, SendDocument):
                assert isinstance(calls[-2], DeleteMessage)
                assert_clean_zip(method.document.path.read_bytes())
            return True

        async def click(index, data):
            query = CallbackQuery(id=str(index), from_user=user, chat_instance="fixture", message=card, data=data)
            await dispatcher.feed_update(bot, Update(update_id=index, callback_query=query))

        monkeypatch.setattr(bot.session, "make_request", record)
        try:
            await click(1, f"export:choose:{save_id}")
            choice = find_save_button(calls[-1], "Ввести ключ вручную")
            await click(2, choice.callback_data)
            reply = Message(message_id=3, date=now, chat=chat, from_user=user,
                            text=KEY.hex(), reply_to_message=prompt)
            await dispatcher.feed_update(bot, Update(update_id=3, message=reply))
            assert isinstance(calls[-1], SendDocument)
            assert not calls[-1].document.path.exists()
        finally:
            await bot.session.close()

    client.portal.call(exercise)


def test_dashboard_loads_integrity_checked_export_controls(client):
    import base64
    import hashlib

    page = client.get("/dashboard")
    script = client.get("/dashboard/assets/dashboard.js")
    integrity = "sha256-" + base64.b64encode(hashlib.sha256(script.content).digest()).decode()
    assert f'integrity="{integrity}"' in page.text
    assert f"'{integrity}'" in page.headers["content-security-policy"]
    assert 'id="clean-zip-dialog"' in page.text
    assert "actions.append(cleanZipButton(save)" in script.text
