"""Account policy applied before any Telegram router handles an update."""

from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from server.services.accounts import ban_notice, is_banned


def account_middleware(state):
    async def check(handler, event, data):
        message = event.message if isinstance(event, CallbackQuery) else event
        user = event.from_user
        if message is None or message.chat.type != ChatType.PRIVATE or user is None:
            return await handler(event, data)
        if isinstance(event, Message):
            words = (event.text or "").split(maxsplit=1)
            if event.successful_payment or (words and words[0].split("@", 1)[0] == "/paysupport"):
                return await handler(event, data)
        if await is_banned(state, user.id):
            notice = ban_notice(state.settings)
            if isinstance(event, CallbackQuery):
                await event.answer(notice, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(notice, parse_mode=None, reply_markup=ReplyKeyboardRemove())
            return None
        await state.db.remember_telegram_user(user.id, user.full_name[:160],
                                     user.username[:64] if user.username else None)
        return await handler(event, data)

    return check
