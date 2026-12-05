import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

from aiogram import Bot
from aiogram.methods import AnswerPreCheckoutQuery, SendInvoice
from aiogram.types import CallbackQuery, Chat, Message, PreCheckoutQuery, SuccessfulPayment, Update, User

from starlette.datastructures import State

from server.main import app
from server.services.plans import effective_plan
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


def test_stars_dispatch_invoice_checkout_and_receipt(client, monkeypatch):
    state = State(app.state._state.copy())
    state.settings = replace(state.settings, bot_token=BOT_TOKEN, pro_stars_30d=150)

    async def checkout():
        calls = []
        bot = Bot(BOT_TOKEN)
        user = User(id=7, is_bot=False, first_name="Buyer")
        message = dict(message_id=1, date=NOW, chat=Chat(id=7, type="private"), from_user=user)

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
            assert await effective_plan(app.state, 7) == "free"
            receipt = SuccessfulPayment(currency="XTR", total_amount=150, invoice_payload=invoice.payload,
                                        telegram_payment_charge_id="paid", provider_payment_charge_id="")
            # A price change after checkout cannot invalidate a genuine receipt.
            state.settings = replace(state.settings, pro_stars_30d=0)
            dispatcher = build_dispatcher(state)
            await dispatcher.feed_update(bot, Update(update_id=5, message=Message(**message, successful_payment=receipt)))
            assert "Оплата получена" in calls[-1].text and "UTC" in calls[-1].text
        finally:
            await bot.session.close()

    client.portal.call(checkout)
    assert client.portal.call(effective_plan, app.state, 7) == "pro"


def test_zero_prices_disable_checkout(client, monkeypatch):
    [reply] = client.portal.call(feed_commands, monkeypatch, [(7, "/pro")])
    assert "недоступна" in reply.text and reply.reply_markup is None
