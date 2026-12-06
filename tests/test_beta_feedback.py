from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

from aiogram import Bot
from aiogram.methods import CopyMessage, SendMessage
from aiogram.types import Chat, Message, PhotoSize, Update, User

from server.config import Settings
from server.main import app
from server.services.plans import BETA_STATUS
from server.telegram.handlers.feedback import CANCEL
from server.telegram.keyboards import DONATE, FEEDBACK, PLAN, PURCHASE
from server.telegram.runtime import build_dispatcher
from tests.dashboard_helpers import feed_commands, link_console, login, upload_game


def test_donation_wallets_are_loaded_only_from_dotenv(tmp_path, monkeypatch):
    config = tmp_path / ".env"
    config.write_text("DONATE_EVM=fixture-file\nDONATE_TON=\n", encoding="utf-8")
    monkeypatch.setattr("server.config.PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("DONATE_EVM", "fixture-environment")
    monkeypatch.setenv("DONATE_TON", "fixture-ignored")
    settings = Settings.load()
    config.write_text("DONATE_EVM=fixture-next-start\n", encoding="utf-8")
    assert settings.donation_wallets == (("EVM", "fixture-file"),)
    assert Settings.load().donation_wallets == (("EVM", "fixture-next-start"),)


def test_beta_upload_and_donation_cards(client, monkeypatch):
    monkeypatch.setattr(app.state, "settings", replace(
        app.state.settings, beta_donate_mode=True, pro_stars_30d=150,
        donation_wallets=(("TON", "fixture<&"),),
    ))
    monkeypatch.setattr(app.state, "pro_bot_url", "https://example.test/buy")
    headers = link_console(client, 7)
    # A one-byte account quota would reject even the first upload under Free.
    monkeypatch.setattr("server.services.quotas.USER_QUOTA", 1)
    for number in range(7):
        assert upload_game(client, headers, f"CUSA{number:05}").status_code == 201
    login(client, 7)
    library = client.get("/dashboard/api/library").json()
    assert len(library["games"]) == 7 and library["plan_label"] == BETA_STATUS
    assert "pro_bot_url" not in library
    dashboard = client.get("/dashboard").text
    assert 'id="pro-purchase"' not in dashboard and 'id="plan"' not in dashboard
    assert "<code>fixture&lt;&amp;</code>" in dashboard and "data-copy-wallet" in dashboard

    start, pro, donate = client.portal.call(
        feed_commands, monkeypatch, [(7, "/start"), (7, "/pro"), (7, DONATE)],
    )
    buttons = {button.text for row in start.reply_markup.keyboard for button in row}
    assert {DONATE, FEEDBACK} <= buttons and {PLAN, PURCHASE}.isdisjoint(buttons)
    assert all(button.text != PLAN for row in donate.reply_markup.keyboard for button in row)
    assert BETA_STATUS not in start.text and pro.text == BETA_STATUS and pro.reply_markup is None
    assert "<code>fixture&lt;&amp;</code>" in donate.text and donate.parse_mode == "HTML"


def test_feedback_reply_and_shared_cooldown(client, monkeypatch):
    admin_id = app.state.settings.admin_telegram_id
    calls = []
    bot = Bot("123456:fixture")
    monkeypatch.setattr(app.state, "restore_notification_bot", bot)
    dispatcher = build_dispatcher(app.state)

    async def record(bot_, method, timeout=None):
        calls.append(method)
        return SimpleNamespace(message_id=100 + len(calls))

    monkeypatch.setattr(bot.session, "make_request", record)

    async def send(user_id, **fields):
        sender = User(id=user_id, is_bot=False, first_name="Fixture", username="fixture")
        number = 1 + len(calls)
        message = Message(
            message_id=number, date=datetime.now(UTC), chat=Chat(id=user_id, type="private"),
            from_user=sender, **fields,
        )
        await dispatcher.feed_update(bot, Update(update_id=number, message=message))

    link_console(client, 7)
    assert client.post("/api/v1/feedback", json={"text": "web"}).status_code == 401
    login(client, 7)

    async def send_photo():
        await send(7, text=FEEDBACK)
        assert calls[-1].reply_markup.keyboard[0][0].text == CANCEL
        await send(7, text=CANCEL)
        await send(7, text="/feedback")
        await send(7, photo=[PhotoSize(file_id="photo", file_unique_id="photo", width=1, height=1)],
                   caption="подпись")

    client.portal.call(send_photo)
    header, copy = calls[3:5]
    assert isinstance(header, SendMessage) and header.chat_id == admin_id
    assert all(value in header.text for value in ("user_id: 7", "@fixture", "Fixture", "free", "Консолей: 1"))
    assert isinstance(copy, CopyMessage) and copy.chat_id == admin_id and copy.from_chat_id == 7
    assert copy.reply_parameters.message_id == 104

    async def try_reply(sender):
        # A rebuilt dispatcher must still know which account owns the copied message.
        nonlocal dispatcher
        dispatcher = build_dispatcher(app.state)
        await send(sender, text="Проверили", reply_to_message=Message(
            message_id=105, date=datetime.now(UTC), chat=Chat(id=sender, type="private"),
        ))

    before = len(calls)
    client.portal.call(try_reply, 8)
    assert len(calls) == before
    client.portal.call(try_reply, admin_id)
    assert calls[-2].chat_id == 7 and calls[-2].text == "📩 Ответ поддержки:\nПроверили"

    web = client.post("/api/v1/feedback", json={"text": "web"})
    assert web.status_code == 429 and web.headers["Retry-After"] == "30"

    async def retry_telegram():
        await send(7, text="/feedback")
        await send(7, text="повтор")
        assert "30 секунд" in calls[-1].text

    client.portal.call(retry_telegram)
    login(client, 9)
    assert client.post("/api/v1/feedback", json={"text": "  "}).status_code == 422
    assert client.post("/api/v1/feedback", json={"text": "web"}).status_code == 204
    assert calls[-1].chat_id == admin_id and calls[-1].text.endswith("\n\nweb")
    client.portal.call(bot.session.close)
