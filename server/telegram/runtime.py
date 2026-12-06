import logging

from aiogram import Dispatcher, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramConflictError
from aiogram.methods import GetUpdates
from aiogram.types import Message

from server.telegram.handlers.aob import build_aob_router
from server.telegram.handlers.adapt import build_adapt_router
from server.telegram.handlers.admin import build_admin_router
from server.telegram.handlers.base import build_base_router
from server.telegram.handlers.cheats import build_cheats_router
from server.telegram.handlers.feedback import build_feedback_form_router, build_feedback_router
from server.telegram.handlers.recovery import build_recovery_router
from server.telegram.handlers.recovery_keys import build_recovery_keys_router
from server.telegram.handlers.regions import build_region_router
from server.telegram.handlers.save_export import build_save_export_router
from server.telegram.handlers.saves import build_saves_router
from server.telegram.handlers.stars import build_stars_router
from server.telegram.middleware.accounts import account_middleware

logger = logging.getLogger("uvicorn.error")

LOGGABLE_COMMANDS = frozenset({"start", "link", "web", "sync", "cheats", "saves", "setplan", "users", "adapt", "plan", "admin", "ban", "unban", "pro", "paysupport"})

def observe_polling():
    receiving = False
    conflict = False

    async def middleware(make_request, bot, method):
        nonlocal receiving, conflict
        if not isinstance(method, GetUpdates):
            return await make_request(bot, method)
        try:
            updates = await make_request(bot, method)
        except TelegramConflictError:
            receiving = False
            if not conflict:
                logger.error("Telegram getUpdates conflict. Check for another poller using the same bot token or an active webhook.")
                conflict = True
            raise
        except TelegramAPIError:
            receiving = False
            raise
        if not receiving:
            logger.info("Telegram polling confirmed: getUpdates succeeded")
            receiving, conflict = True, False
        return updates

    return middleware


async def log_incoming_message(handler, message: Message, data):
    text = (message.text or message.caption or "").lstrip()
    label = "-"
    if text.startswith("/"):
        command = text.split(maxsplit=1)[0][1:].split("@", 1)[0]
        label = command if command in LOGGABLE_COMMANDS else "unknown"
    logger.info("Telegram message received: chat.type=%s command=%s", message.chat.type, label)
    return await handler(message, data)

def build_dispatcher(state):
    dispatcher = Dispatcher()
    dispatcher.message.outer_middleware(log_incoming_message)
    feedback_form = build_feedback_form_router(state)
    check_account = account_middleware(state, feedback_form)
    dispatcher.message.outer_middleware(check_account)
    dispatcher.callback_query.outer_middleware(check_account)
    for child in (build_stars_router(state), build_feedback_router(state), feedback_form, build_aob_router(state), build_recovery_keys_router(state), build_save_export_router(state),
                  build_recovery_router(state), build_admin_router(state), build_adapt_router(state), build_saves_router(state),
                  build_base_router(state), build_cheats_router(state), build_region_router(state)):
        child.message.filter(F.chat.type == ChatType.PRIVATE, F.from_user)
        child.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
        dispatcher.include_router(child)
    return dispatcher
