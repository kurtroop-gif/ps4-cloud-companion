"""Account policy applied before any Telegram router handles an update."""

from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from server.services.accounts import ban_notice, is_banned


def account_middleware(state, feedback_form):
    async def check(handler, event, data):
        message = event.message if isinstance(event, CallbackQuery) else event
        user = event.from_user
        if message is None or message.chat.type != ChatType.PRIVATE or user is None:
            return await handler(event, data)
        if isinstance(event, Message) and event.successful_payment:
            return await handler(event, data)
        if await is_banned(state, user.id):
            notice = ban_notice()
            if isinstance(event, CallbackQuery):
                await event.answer(notice, show_alert=True)
            elif isinstance(event, Message):
                # Keep support available without dispatching to other account features.
                result = await feedback_form.propagate_event(update_type="message", event=event, **data)
                if result is not UNHANDLED:
                    return result
                await event.answer(notice, parse_mode=None, reply_markup=ReplyKeyboardRemove())
            return None
        await state.db.remember_telegram_user(user.id, user.full_name[:160],
                                     user.username[:64] if user.username else None)
        return await handler(event, data)

    return check
