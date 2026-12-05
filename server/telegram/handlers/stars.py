import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice

from server.services.accounts import is_banned
from server.services.plans import plan_status
from server.services.stars import TERMS, invoice_payload, invoice_term, offers
from server.telegram.keyboards import PLAN_LABELS, PURCHASE

logger = logging.getLogger("uvicorn.error")


def plan_text(status):
    return f"Тариф: {PLAN_LABELS[status.plan]}{status.detail}"


def can_purchase(status):
    return status.plan == "free" or (status.plan == "pro" and status.pro_expires_at is not None)


def build_stars_router(state):
    router = Router(name="stars")
    settings = state.settings

    @router.message(Command("pro"))
    @router.message(F.text == PURCHASE)
    @router.message(CommandStart(deep_link=True, magic=F.args == "pro"))
    async def choose_pro(message):
        status = await plan_status(state, message.from_user.id)
        prices = offers(settings)
        if not prices or not can_purchase(status):
            text = "Покупка Pro сейчас недоступна." if not prices else "Продление не требуется."
            await message.answer(plan_text(status) + "\n" + text)
            return
        buttons = [[InlineKeyboardButton(text=f"{TERMS[days]} · {price} ⭐", callback_data=f"pro:buy:{days}")]
                   for days, price in prices.items()]
        await message.answer(plan_text(status) + "\nВыберите срок Pro. Оплата разовая, без автосписаний.",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

    @router.callback_query(F.data.in_(tuple(f"pro:buy:{days}" for days in TERMS)))
    async def send_invoice(query, bot):
        user_id = query.from_user.id
        days = int(query.data.rsplit(":", 1)[1])
        price = offers(settings).get(days)
        if not price or not can_purchase(await plan_status(state, user_id)):
            await query.answer("Этот вариант Pro сейчас недоступен.", show_alert=True)
            return
        await query.answer()
        await bot.send_invoice(
            chat_id=user_id, title=f"Cloud Companion Pro · {TERMS[days]}",
            description="Библиотека без лимитов тарифа Free. Разовая оплата через Telegram Stars.",
            payload=invoice_payload(settings.bot_token, user_id, days, price), currency="XTR",
            provider_token="", prices=[LabeledPrice(label=f"Pro · {TERMS[days]}", amount=price)],
            start_parameter="pro",
        )

    @router.pre_checkout_query()
    async def approve_purchase(query):
        user_id = query.from_user.id
        days = invoice_term(settings.bot_token, user_id, query.invoice_payload,
                            query.currency, query.total_amount)
        ok = (days is not None and offers(settings).get(days) == query.total_amount
              and not await is_banned(state, user_id)
              and can_purchase(await plan_status(state, user_id)))
        await query.answer(ok=ok, error_message=None if ok else "Инвойс недоступен. Откройте /pro заново.")

    @router.message(F.successful_payment)
    async def apply_purchase(message):
        payment = message.successful_payment
        user_id = message.from_user.id
        days = invoice_term(settings.bot_token, user_id, payment.invoice_payload,
                            payment.currency, payment.total_amount)
        if days is None or not payment.telegram_payment_charge_id:
            logger.error("Received a Telegram Stars receipt that did not match its invoice")
            await message.answer("Не удалось сверить платёж. Обратитесь в /paysupport.")
            return
        async with state.user_locks[user_id]:
            credited = await state.db.apply_stars_payment(
                user_id, payment.telegram_payment_charge_id, payment.invoice_payload, payment.total_amount, days,
            )
            status = await plan_status(state, user_id) if credited else None
        if status:
            await message.answer("Оплата получена.\n" + plan_text(status))

    @router.message(Command("paysupport"))
    async def payment_support(message):
        contact = settings.admin_contact or "администратор сервера"
        await message.answer(
            f"Поддержка по оплате: {contact}. Укажите дату и сумму из квитанции Telegram.",
            parse_mode=None,
        )

    return router
