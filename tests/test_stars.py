import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.methods import AnswerPreCheckoutQuery, SendInvoice
from aiogram.types import CallbackQuery, Chat, Message, PreCheckoutQuery, SuccessfulPayment, Update, User

from starlette.datastructures import State

from server.main import app
from server.services.plans import effective_plan
from server.telegram.keyboards import PLAN, register_menu
from server.telegram.runtime import build_dispatcher
from tests.dashboard_helpers import feed_commands, link_console, login, upload_game

BOT_TOKEN = "123456:fixture"
NOW = datetime(2032, 1, 1, tzinfo=UTC)


def test_purchase_and_renew_pro_from_existing_expiry(client):
    pay = app.state.db.apply_stars_payment
    assert client.portal.call(partial(pay, 7, "first", "invoice-one", 150, 30, now=NOW))
    login(client, 7)
    library = client.get("/dashboard/api/library").json()
    assert (library["plan"], library["pro_expires_at"]) == ("pro", (NOW + timedelta(days=30)).isoformat())
    assert client.portal.call(partial(pay, 7, "second", "invoice-two", 150, 30, now=NOW + timedelta(days=3)))
    assert client.get("/dashboard/api/library").json()["pro_expires_at"] == (NOW + timedelta(days=60)).isoformat()


def test_duplicate_charge_and_lifetime_pro(client):
    db = app.state.db

    async def receive_twice():
        args = (7, "duplicate", "invoice", 150, 30)
        return await asyncio.gather(*(db.apply_stars_payment(*args, now=NOW) for _ in range(2)))

    assert sorted(client.portal.call(receive_twice)) == [False, True]
    assert client.portal.call(db.one, "SELECT COUNT(*) AS count FROM payments", ())["count"] == 1
    assert client.portal.call(db.account_plan, 7)["pro_expires_at"] == (NOW + timedelta(days=30)).isoformat()
    assert client.portal.call(partial(db.apply_stars_payment, 7, "forever", "invoice", 2500, 0, now=NOW))
    assert client.portal.call(partial(db.apply_stars_payment, 7, "late", "invoice", 150, 30, now=NOW))
    assert client.portal.call(db.account_plan, 7)["pro_expires_at"] is None


def test_expiry_uses_free_rules_without_deleting_saves(client):
    db = app.state.db
    headers = link_console(client, 7)
    assert client.portal.call(partial(db.apply_stars_payment, 7, "purchase", "invoice", 150, 30, now=NOW))
    games = [f"CUSA{n:05}" for n in range(1, 8)]
    for title in games[:6]:
        assert upload_game(client, headers, title).status_code == 201

    expiry = datetime.now(UTC) - timedelta(seconds=1)

    async def expire():
        async with db.transaction():
            await db.connection.execute("UPDATE users SET pro_expires_at=? WHERE telegram_id=7", (expiry.isoformat(),))

    client.portal.call(expire)
    assert client.portal.call(effective_plan, app.state, 7) == "free"
    assert upload_game(client, headers, games[-1]).status_code == 409
    assert client.portal.call(db.one, "SELECT COUNT(*) AS count FROM saves WHERE telegram_id=7", ())["count"] == 6
    login(client, 7)
    library = client.get("/dashboard/api/library").json()
    assert (library["plan"], library["pro_expires_at"]) == ("free", expiry.isoformat())
    assert client.portal.call(partial(db.apply_stars_payment, 7, "restart", "invoice", 150, 30, now=NOW))
    assert client.portal.call(db.account_plan, 7)["pro_expires_at"] == (NOW + timedelta(days=30)).isoformat()


@pytest.mark.parametrize("user_id", [7, 42])
def test_stars_dispatch_invoice_checkout_and_receipt(client, monkeypatch, user_id):
    state = State(app.state._state.copy())
    state.settings = replace(state.settings, bot_token=BOT_TOKEN, pro_stars_30d=150)

    async def checkout():
        calls = []
        bot = Bot(BOT_TOKEN)
        user = User(id=user_id, is_bot=False, first_name="Buyer")
        message = dict(message_id=1, date=NOW, chat=Chat(id=user_id, type="private"), from_user=user)

        async def record(bot_, method, timeout=None):
            calls.append(method)
            return True

        monkeypatch.setattr(bot.session, "make_request", record)
        dispatcher = build_dispatcher(state)
        try:
            await dispatcher.feed_update(bot, Update(update_id=1, message=Message(**message, text="/start pro")))
            assert calls[-1].reply_markup.inline_keyboard[0][0].callback_data == "pro:buy:30"
            await dispatcher.feed_update(bot, Update(update_id=2, callback_query=CallbackQuery(
                id="offer", from_user=user, chat_instance="chat", message=Message(**message), data="pro:buy:30",
            )))
            invoice = calls[-1]
            assert isinstance(invoice, SendInvoice)
            assert invoice.currency == "XTR" and invoice.provider_token == "" and invoice.prices[0].amount == 150
            for index, amount in enumerate((149, 150), 3):
                await dispatcher.feed_update(bot, Update(update_id=index, pre_checkout_query=PreCheckoutQuery(
                    id=str(index), from_user=user, currency="XTR", total_amount=amount, invoice_payload=invoice.payload,
                )))
                assert isinstance(calls[-1], AnswerPreCheckoutQuery)
                assert calls[-1].ok == (amount == 150)
            assert await effective_plan(app.state, user_id) == ("admin" if user_id == 42 else "free")
            receipt = SuccessfulPayment(currency="XTR", total_amount=150, invoice_payload=invoice.payload,
                                        telegram_payment_charge_id="paid", provider_payment_charge_id="")
            # A price change after checkout cannot invalidate a genuine receipt.
            state.settings = replace(state.settings, pro_stars_30d=0)
            dispatcher = build_dispatcher(state)
            await dispatcher.feed_update(bot, Update(update_id=5, message=Message(**message, successful_payment=receipt)))
            assert "Оплата получена" in calls[-1].text
        finally:
            await bot.session.close()

    client.portal.call(checkout)
    account = client.portal.call(app.state.db.account_plan, user_id)
    assert account["plan"] == "pro" and account["pro_expires_at"]
    assert client.portal.call(effective_plan, app.state, user_id) == ("admin" if user_id == 42 else "pro")


def test_zero_prices_disable_checkout(client, monkeypatch):
    [reply] = client.portal.call(feed_commands, monkeypatch, [(7, "/pro")])
    assert "недоступна" in reply.text and reply.reply_markup is None


def test_plan_card_entry_points_and_admin_offers(client, monkeypatch):
    monkeypatch.setattr(app.state, "settings", replace(
        app.state.settings, pro_stars_30d=151, pro_stars_365d=907, pro_stars_lifetime=2513,
    ))
    *free_replies, admin_reply = client.portal.call(
        feed_commands, monkeypatch, [(7, PLAN), (7, "/plan"), (7, "/pro"), (42, "/plan")],
    )
    for reply in free_replies:
        assert reply.text == free_replies[0].text
        assert "Free" in reply.text and "500 МиБ" in reply.text
    assert "Admin" in admin_reply.text and "Права администратора активны" in admin_reply.text
    for reply in (*free_replies, admin_reply):
        assert "Безлимит игр, версий и профилей PS4" in reply.text
        assert "в ту же секунду после оплаты" in reply.text
        buttons = [row[0] for row in reply.reply_markup.inline_keyboard]
        assert [(button.text, button.callback_data) for button in buttons] == [
            ("30 дней · 151 ⭐", "pro:buy:30"),
            ("1 год · 907 ⭐", "pro:buy:365"),
            ("Навсегда · 2513 ⭐", "pro:buy:0"),
        ]
        assert all(button.text in reply.text for button in buttons)


@pytest.mark.parametrize("beta_donate_mode", [False, True])
def test_command_menu_payment_support_scopes(client, beta_donate_mode):
    bot = AsyncMock()
    client.portal.call(partial(register_menu, bot, [42], beta_donate_mode=beta_donate_mode, show_pro=True))
    published = {
        getattr(call.kwargs["scope"], "chat_id", None): {item.command for item in call.args[0]}
        for call in bot.set_my_commands.await_args_list
    }
    assert set(published) == {None, 42}
    for commands in published.values():
        assert {"feedback", "donate"} <= commands
        assert {"paysupport", "pro", "plan"} & commands == (
            set() if beta_donate_mode else {"paysupport", "pro", "plan"}
        )
    assert "admin" in published[42] and "admin" not in published[None]


@pytest.mark.parametrize("beta_donate_mode", [False, True])
def test_anonymous_payment_support_including_banned_users(client, monkeypatch, beta_donate_mode):
    monkeypatch.setattr(app.state, "settings", replace(app.state.settings, beta_donate_mode=beta_donate_mode))
    submit = AsyncMock()
    monkeypatch.setattr("server.telegram.handlers.feedback.submit_feedback", submit)
    client.portal.call(app.state.db.remember_telegram_user, 8, "Fixture", None)
    assert client.portal.call(app.state.db.set_ban, 8, True)
    support, blocked, blocked_support, sent, still_blocked, feedback = client.portal.call(
        feed_commands, monkeypatch,
        [(7, "/paysupport"), (8, PLAN), (8, "/paysupport"), (8, "Вопрос об оплате"), (8, "/web"), (8, "/feedback")],
    )
    assert all("@support_fixture" not in reply.text for reply in (
        support, blocked, blocked_support, sent, still_blocked, feedback,
    ))
    assert "дату и сумму" in support.text and blocked_support.text == support.text
    assert "заблокированы" in blocked.text and "/feedback" in blocked.text
    assert "Обращение отправлено" in sent.text and sent.reply_markup.remove_keyboard
    assert still_blocked.text == blocked.text
    assert "Отправьте текст" in feedback.text
    submit.assert_awaited_once()
    assert submit.await_args.args[1] == 8
