from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from server.main import app
from server.telegram.runtime import build_dispatcher
from server.web.auth import issue_link
from tests.dashboard_helpers import (
    feed_commands,
    link_console,
    login,
    upload_game,
    web_token,
)
from tests.fixtures.saves import SOURCE


def test_web_command_and_one_time_login(client, monkeypatch):
    [reply] = client.portal.call(feed_commands, monkeypatch, [(42, "/web")])
    button = reply.reply_markup.inline_keyboard[0][0]
    assert button.web_app is None
    url = button.url
    token = web_token(url)
    assert url.startswith("https://companion.test/")
    assert client.head(url).status_code == 200
    assert client.head("/dashboard/api/session").status_code == 405
    page = client.get(url, headers={"Sec-Purpose": "prefetch"})
    assert page.status_code == 200 and len(page.content) < 30 * 1024
    assert "script-src 'sha256-" in page.headers["content-security-policy"]
    assert client.get("/dashboard/api/library").status_code == 401
    speculative = client.post("/dashboard/api/session", json={"token": token},
                              headers={"Sec-Purpose": "prefetch;prerender"})
    assert speculative.status_code == 425 and "set-cookie" not in speculative.headers
    session = client.post("/dashboard/api/session", json={"token": token})
    assert session.status_code == 204
    assert all(flag in session.headers["set-cookie"] for flag in ("HttpOnly", "Secure", "SameSite=lax"))
    assert client.get("/dashboard/api/library").json() == {
        "plan": "admin", "consoles": [], "libraries": [], "games": [], "saves": [], "next": None,
    }
    assert client.post("/dashboard/api/session", json={"token": token}).status_code == 401

    expired = client.portal.call(issue_link, app.state.db, "https://companion.test", 42)
    async def expire_link():
        async with app.state.db.connection.execute("UPDATE web_tokens SET expires_at=0 WHERE kind='link'"):
            pass
    client.portal.call(expire_link)
    assert client.post("/dashboard/api/session", json={"token": web_token(expired)}).status_code == 401
    assert client.delete("/dashboard/api/session").status_code == 204
    assert client.get("/dashboard/api/library").status_code == 401



def test_unlink_console_revokes_only_its_token(client):
    first = client.post("/auth/init", json={"console_name": "PS4"}).json()
    second = client.post("/auth/init", json={"console_name": "PS4"}).json()
    for device in (first, second):
        assert client.portal.call(app.state.db.link_device, device["code"], 42)
    first_token = client.get("/auth/poll", params={"device_id": first["device_id"]}).json()["api_token"]
    headers = {"Authorization": f"Bearer {first_token}"}
    params = {"title_id": SOURCE, "game_name": "Bloodborne"}
    assert client.post("/saves/upload", params=params, content=b"PS4CS\x01fixture",
                       headers=headers).status_code == 201

    login(client, 42)
    current, old = client.get("/dashboard/api/library").json()["consoles"]
    url = f"/dashboard/api/consoles/{old['id']}"
    login(client, 99)
    assert client.delete(url).status_code == 404
    login(client, 42)
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404
    library = client.get("/dashboard/api/library").json()
    assert library["consoles"] == [current] and len(library["saves"]) == 1
    assert client.get("/saves/list", headers=headers).status_code == 401
    assert client.get("/auth/poll", params={"device_id": second["device_id"]}).json()["status"] == "linked"



def test_admin_toggle_and_global_ban(client, monkeypatch):
    from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
    from aiogram.types import CallbackQuery, MessageEntity

    from server.services.accounts import get_account
    from server.telegram.keyboards import ADMIN, DONATE, FEEDBACK, LINK, PLAN

    headers = link_console(client, 7)
    login(client, 7)
    assert upload_game(client, headers, SOURCE).status_code == 201
    preban_link = client.portal.call(issue_link, app.state.db, "https://companion.test", 7)
    notice = "🚫 Вы заблокированы администратором. Для уточнения причин напишите боту через /feedback."

    async def feed(user_id, *, text=None, data=None):
        bot = Bot("123456:fixture")
        events = []
        sender = User(id=user_id, is_bot=False, first_name="Имя" if user_id == 7 else "Владелец",
                      username="sample_user" if user_id == 7 else None)
        chat = Chat(id=user_id, type="private")
        incoming = Message(message_id=1, date=datetime.now(timezone.utc), chat=chat, from_user=sender,
                           text=text or "Карточка",
                           entities=[MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))]
                           if text and text.startswith("/") else None)

        async def record(bot_, method, timeout=None):
            events.append(method)
            return True

        monkeypatch.setattr(bot.session, "make_request", record)
        dispatcher = build_dispatcher(app.state)
        try:
            update = (Update(update_id=1, callback_query=CallbackQuery(
                id="test", from_user=sender, chat_instance="fixture", message=incoming, data=data,
            )) if data else Update(update_id=1, message=incoming))
            await dispatcher.feed_update(bot, update)
        finally:
            await bot.session.close()
        return events

    def request_bot(user, **update):
        from functools import partial
        return client.portal.call(partial(feed, user, **update))

    [start] = request_bot(7, text="/start")
    labels = [key.text for row in start.reply_markup.keyboard for key in row]
    assert {DONATE, FEEDBACK, PLAN} <= set(labels)
    assert ADMIN not in labels and start.reply_markup.is_persistent
    [help_reply] = request_bot(7, text="/help")
    assert help_reply.text == start.text
    assert start.parse_mode == "HTML" and start.link_preview_options.is_disabled
    assert "Open Source" in start.text
    repository = "https://github.com/kurtroop-gif/ps4-cloud-companion"
    assert f'<a href="{repository}">Исходный код</a>' in start.text
    assert f'<a href="{repository}/releases">Релизы на GitHub</a>' in start.text
    for item in ("https://companion.test/install", "AES-256-CTR", "USB", "шестизначный код с экрана PS4",
                 "/saves", "/web", "/cheats", "/recovery", "/pro", "Free"):
        assert item in start.text
    assert "/link" not in start.text
    [pairing_prompt] = request_bot(7, text=LINK)
    assert pairing_prompt.text == "Введите шестизначный код с экрана консоли."
    [start_admin] = request_bot(42, text="/start")
    assert "Admin" in start_admin.text
    assert ADMIN in [key.text for row in start_admin.reply_markup.keyboard for key in row]
    [plan] = request_bot(7, text=PLAN)
    assert "Free" in plan.text and "500 МиБ" in plan.text

    assert request_bot(7, text="/ban 42") == []
    [rejected] = request_bot(7, data="admin:plan:7:pro")
    assert isinstance(rejected, AnswerCallbackQuery) and rejected.show_alert
    cards = request_bot(42, text=ADMIN)
    card = next(message for message in cards if message.text.startswith("7 ·"))
    assert "@sample_user" in card.text and "сейвов: 1" in card.text
    assert "⭐ Назначить Pro" in card.reply_markup.inline_keyboard[0][0].text

    def admin_click(data, expected):
        _, edit = request_bot(42, data=data)
        assert isinstance(edit, EditMessageText)
        assert expected in edit.text
        return edit

    assert "⬇️ Отключить Pro" in admin_click("admin:plan:7:pro", "⭐ Pro").reply_markup.inline_keyboard[0][0].text
    admin_click("admin:plan:7:free", "🆓 Free")
    assert "✅ Разбанить" in admin_click("admin:ban:7:1", "🚫 Забанен").reply_markup.inline_keyboard[0][1].text
    [command_denied] = request_bot(7, text="/adapt")
    [click_denied] = request_bot(7, data="saves:0")
    assert isinstance(command_denied, SendMessage) and command_denied.text == notice
    assert isinstance(click_denied, AnswerCallbackQuery) and click_denied.text == notice
    assert client.get("/dashboard").status_code == 403
    assert client.get("/dashboard/api/library").json()["detail"] == notice
    assert client.post("/dashboard/api/session", json={"token": web_token(preban_link)}).json()["detail"] == notice
    refused = upload_game(client, headers, SOURCE)
    assert refused.status_code == 403 and refused.json()["detail"] == notice

    admin_click("admin:ban:7:0", "🆓 Free")
    assert client.get("/dashboard/api/library").status_code == 200
    assert upload_game(client, headers, SOURCE).status_code == 201
    assert not client.portal.call(get_account, app.state, 7)["is_banned"]
    [text_ban] = request_bot(42, text="/ban 7")
    assert "заблокирован" in text_ban.text
    [text_unban] = request_bot(42, text="/unban 7")
    assert "разблокирован" in text_unban.text
    [admin_protected] = request_bot(42, text="/ban 42")
    assert "недоступно" in admin_protected.text
