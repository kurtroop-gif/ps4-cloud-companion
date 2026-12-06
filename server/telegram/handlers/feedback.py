from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from server.services.donations import DONATION_NOTICE
from server.services.feedback import (
    RATE_NOTICE,
    UNAVAILABLE,
    FeedbackRateLimited,
    FeedbackUnavailable,
    deliver_reply,
    submit_feedback,
)
from server.services.stars import offers
from server.telegram.keyboards import DONATE, FEEDBACK, menu

CANCEL = "❌ Отмена"


class FeedbackForm(StatesGroup):
    waiting = State()


def build_feedback_router(app):
    router = Router(name="feedback")
    settings = app.settings

    def main_menu(user_id):
        return menu(
            user_id in settings.admin_ids, beta_donate_mode=settings.beta_donate_mode,
            show_pro=bool(offers(settings)),
        )

    async def feedback_recipient(message):
        if message.from_user.id != settings.admin_telegram_id or not message.reply_to_message:
            return False
        user_id = await app.db.feedback_recipient(message.chat.id, message.reply_to_message.message_id)
        return {"recipient": user_id} if user_id is not None else False

    @router.message(feedback_recipient)
    async def reply(message, bot, recipient):
        try:
            await deliver_reply(bot, message, recipient)
        except TelegramAPIError:
            await message.answer("Не удалось доставить ответ пользователю.")
        else:
            await message.answer("Ответ доставлен.")

    @router.message(F.text == DONATE)
    async def donations(message, state):
        await state.clear()
        wallets = "\n".join(f"{network} · <code>{escape(address)}</code>"
                            for network, address in settings.donation_wallets)
        await message.answer(
            f"<b>{DONATE}</b>\n\n{DONATION_NOTICE}\n\n{wallets or 'Адреса пока не настроены.'}",
            parse_mode="HTML", reply_markup=main_menu(message.from_user.id),
        )

    @router.message(Command("feedback"))
    @router.message(F.text == FEEDBACK)
    async def start(message, state):
        await state.set_state(FeedbackForm.waiting)
        keyboard = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=CANCEL)]], resize_keyboard=True)
        await message.answer("Отправьте текст, фото или документ. К вложению можно добавить подпись.",
                             reply_markup=keyboard)

    @router.message(FeedbackForm.waiting, F.text == CANCEL)
    async def cancel(message, state):
        await state.clear()
        await message.answer("Обращение отменено.", reply_markup=main_menu(message.from_user.id))

    @router.message(FeedbackForm.waiting)
    async def receive(message, state):
        if not (message.text or message.photo or message.document):
            await message.answer("Отправьте текст, фото или документ.")
            return
        try:
            await submit_feedback(app, message.from_user.id, message=message)
        except FeedbackRateLimited:
            await message.answer(RATE_NOTICE)
        except FeedbackUnavailable:
            await message.answer(UNAVAILABLE)
        else:
            await state.clear()
            await message.answer("Обращение отправлено. Ответ придёт сюда.",
                                 reply_markup=main_menu(message.from_user.id))

    return router
