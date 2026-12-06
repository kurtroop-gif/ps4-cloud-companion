import time

from aiogram.exceptions import TelegramAPIError
from aiogram.types import LinkPreviewOptions, ReplyParameters

from server.services.plans import plan_status

FEEDBACK_INTERVAL = 30
RATE_NOTICE = "Можно отправлять одно обращение в 30 секунд."
UNAVAILABLE = "Поддержка временно недоступна. Попробуйте позже."
REPLY_PREFIX = "📩 Ответ поддержки:"


class FeedbackRateLimited(Exception):
    pass


class FeedbackUnavailable(Exception):
    pass


async def submit_feedback(state, user_id, *, text=None, message=None):
    bot = state.restore_notification_bot
    if bot is None:
        raise FeedbackUnavailable
    if not await state.db.reserve_feedback(user_id, time.time(), FEEDBACK_INTERVAL):
        raise FeedbackRateLimited

    admin_id = state.settings.admin_telegram_id
    account = await state.db.get_account(user_id)
    status = await plan_status(state, user_id)
    username = account["username"] if account else None
    name = account["display_name"] if account else None
    consoles = account["consoles"] if account else 0
    header = (
        f"💬 Обратная связь\nuser_id: {user_id}\n"
        f"Пользователь: {'@' + username if username else '—'}\n"
        f"Имя: {name or '—'}\nТариф: {status.plan}{status.detail}\nКонсолей: {consoles}"
    )
    try:
        notification = await bot.send_message(
            admin_id, header if text is None else f"{header}\n\n{text}",
            parse_mode=None, link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        await state.db.remember_feedback_message(admin_id, notification.message_id, user_id)
        if message is not None:
            copy = await bot.copy_message(
                admin_id, message.chat.id, message.message_id,
                reply_parameters=ReplyParameters(message_id=notification.message_id),
            )
            await state.db.remember_feedback_message(admin_id, copy.message_id, user_id)
    except TelegramAPIError as error:
        raise FeedbackUnavailable from error


async def deliver_reply(bot, message, user_id):
    if message.text and len(message.text) <= 4000:
        await bot.send_message(user_id, f"{REPLY_PREFIX}\n{message.text}", parse_mode=None)
    else:
        header = await bot.send_message(user_id, REPLY_PREFIX)
        await bot.copy_message(
            user_id, message.chat.id, message.message_id,
            reply_parameters=ReplyParameters(message_id=header.message_id),
        )
