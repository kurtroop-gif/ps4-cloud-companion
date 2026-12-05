from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from server.main import app
from server.telegram.runtime import build_dispatcher
from server.web.auth import issue_link


async def feed_commands(monkeypatch, commands):
    bot = Bot("123456:fixture")
    dispatcher = build_dispatcher(app.state)
    calls = []

    async def record(bot_, method, timeout=None):
        calls.append(method)
        return True

    monkeypatch.setattr(bot.session, "make_request", record)
    try:
        for index, (user_id, command) in enumerate(commands):
            user = User(id=user_id, is_bot=False, first_name="Fixture")
            message = Message(message_id=index + 1, date=datetime.now(timezone.utc),
                              chat=Chat(id=user_id, type="private"), from_user=user, text=command)
            await dispatcher.feed_update(bot, Update(update_id=index + 1, message=message))
        return calls
    finally:
        await bot.session.close()



def web_token(url):
    link = urlsplit(url)
    assert link.path == "/dashboard" and not link.query
    return parse_qs(link.fragment)["token"][0]



def login(client, user_id):
    url = client.portal.call(issue_link, app.state.db, "https://companion.test", user_id)
    assert client.post("/dashboard/api/session", json={"token": web_token(url)}).status_code == 204



def link_console(client, user_id):
    device = client.post("/auth/init").json()
    assert client.portal.call(app.state.db.link_device, device["code"], user_id)
    token = client.get("/auth/poll", params={"device_id": device["device_id"]}).json()["api_token"]
    return {"Authorization": f"Bearer {token}"}



def upload_game(client, headers, title_id):
    return client.post("/saves/upload", params={"title_id": title_id, "game_name": title_id},
                       content=b"PS4CS\x01fixture", headers=headers)



async def walk_save_tree(monkeypatch, owner, verify):
    from aiogram.methods import SendDocument
    from aiogram.types import CallbackQuery

    bot = Bot("123456:fixture")
    dispatcher = build_dispatcher(app.state)
    methods, files = [], []
    serial = 0

    async def record(bot_, method, timeout=None):
        methods.append(method)
        if isinstance(method, SendDocument):
            files.append((method.document.filename, method.document.path.read_bytes()))
        return True

    monkeypatch.setattr(bot.session, "make_request", record)

    async def send(*, text=None, data=None, user=owner):
        nonlocal serial
        serial += 1
        sender = User(id=user, is_bot=False, first_name="Fixture")
        chat = Chat(id=user, type="private")
        message = Message(message_id=serial, date=datetime.now(timezone.utc), chat=chat,
                          from_user=sender, text=text or "Предыдущая карточка")
        if data:
            callback = CallbackQuery(id=str(serial), from_user=sender, chat_instance="fixture",
                                     message=message, data=data)
            update = Update(update_id=serial, callback_query=callback)
        else:
            update = Update(update_id=serial, message=message)
        before = len(methods)
        await dispatcher.feed_update(bot, update)
        return methods[before:]

    try:
        await verify(send, files)
    finally:
        await bot.session.close()



def find_save_button(view, prefix):
    return next(button for row in view.reply_markup.inline_keyboard
                for button in row if button.text.startswith(prefix))
