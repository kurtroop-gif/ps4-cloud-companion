"""Telegram reply keyboard and command scopes."""

import asyncio
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

SAVES = "💾 Мои сохранения"
ADAPT = "📦 Адаптировать сейв"
WEB = "🌐 Веб-дашборд"
LINK = "🔗 Привязать консоль"
CHEATS = "🎮 Читы AOB"
PURCHASE = "⭐ Оформить Pro"
PLAN = "⭐ Мой тариф"
DONATE = "☕ Поддержать проект"
FEEDBACK = "💬 Обратная связь"
ADMIN = "👑 Админ-панель"

USER_ACTIONS = {"saves": SAVES, "adapt": ADAPT, "web": WEB, "link": LINK, "cheats": CHEATS, "plan": PLAN}
USER_ACTIONS["feedback"] = FEEDBACK
USER_ACTIONS["help"] = "Как установить Cloud Companion"
USER_ACTIONS["recovery"] = "Резервная копия ключа PS4"
ADMIN_ACTIONS = {"admin": ADMIN, "users": "Список пользователей", "setplan": "Изменить тариф",
                 "ban": "Заблокировать пользователя", "unban": "Разблокировать пользователя",
                 "sync": "Обновить каталоги"}
PLAN_LABELS = {"admin": "👑 Admin", "pro": "⭐ Pro", "free": "🆓 Free"}


def menu(is_admin, *, beta_donate_mode=False, show_pro=False):
    plan_row = [CHEATS] if beta_donate_mode else [CHEATS, PLAN]
    rows = [[SAVES, ADAPT], [WEB, LINK], plan_row, [DONATE, FEEDBACK]]
    if show_pro and not beta_donate_mode:
        rows.append([PURCHASE])
    if is_admin:
        rows.append([ADMIN])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True, is_persistent=True,
    )


async def register_menu(bot, admin_ids, *, beta_donate_mode=False, show_pro=False):
    user_commands = [BotCommand(command="start", description="Главное меню"),
                     *(BotCommand(command=key, description=value) for key, value in USER_ACTIONS.items()
                       if not (beta_donate_mode and key == "plan"))]
    user_commands.append(BotCommand(command="donate", description=DONATE))
    if not beta_donate_mode:
        user_commands.append(BotCommand(command="paysupport", description="Поддержка по оплате"))
    if show_pro and not beta_donate_mode:
        user_commands.append(BotCommand(command="pro", description="Оформить или продлить Pro за Stars"))
    admin_commands = user_commands + [
        BotCommand(command=key, description=value) for key, value in ADMIN_ACTIONS.items()
    ]

    async def publish(commands, scope=None):
        try:
            await bot.set_my_commands(commands, scope=scope, request_timeout=5)
        except TelegramAPIError as error:
            logging.getLogger("uvicorn.error").warning(
                "Telegram command menu update failed (%s)", type(error).__name__
            )

    await asyncio.gather(publish(user_commands), *(
        publish(admin_commands, BotCommandScopeChat(chat_id=admin)) for admin in admin_ids
    ))
