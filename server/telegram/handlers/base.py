import logging

import aiosqlite
from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from server.security import CODE_PATTERN
from server.services.plans import plan_status
from server.services.stars import offers
from server.services.recovery import RECOVERY_KIT
from server.telegram.handlers.recovery_keys import escrow_keyboard
from server.telegram.handlers.stars import can_purchase, plan_text
from server.telegram.keyboards import LINK, PLAN, WEB, menu
from server.web.auth import issue_link

logger = logging.getLogger("uvicorn.error")


def build_base_router(state):
    router = Router()
    router.message.filter(F.chat.type == ChatType.PRIVATE, F.from_user)
    router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

    @router.message(CommandStart())
    async def start(message: Message):
        status = await plan_status(state, message.from_user.id)
        await message.answer(
            plan_text(status) + "\n"
            "Отправьте шестизначный код с экрана, чтобы привязать консоль. Команда /saves откроет список сохранений.",
            reply_markup=menu(status.plan == "admin", show_pro=bool(offers(state.settings)) and can_purchase(status)),
        )

    @router.message(Command("help"))
    async def help_message(message: Message):
        installer = state.settings.dashboard_base_url + "/install"
        await message.answer(
            f"Установка Cloud Companion для PS4\n{installer}\n\n"
            "Установите PKG через GoldHEN, запустите установщик и откройте игру. "
            "Отправьте /link и код с экрана в этот чат. "
            "/recovery — памятка по ключу, /saves — библиотека, /cheats — читы, /web — дашборд.",
            parse_mode=None,
        )

    async def reply_to_pairing(message: Message, code: str):
        if not CODE_PATTERN.fullmatch(code):
            await message.answer("Введите /link и шестизначный код с экрана консоли.")
            return
        try:
            linked = await state.db.link_device(code, message.from_user.id)
        except aiosqlite.Error as error:
            logger.error("Telegram /link database error (%s)", type(error).__name__)
            await message.answer("Не удалось привязать консоль. Попробуйте ещё раз.")
            return
        if linked:
            await message.answer("Консоль привязана.\n\n" + RECOVERY_KIT, reply_markup=await escrow_keyboard(state, message.from_user.id))
        else:
            await message.answer("Код истёк или уже использован. Запросите новый код на консоли.")

    @router.message(F.text == LINK)
    @router.message(Command("link"))
    async def link(message: Message, command: CommandObject | None = None):
        await reply_to_pairing(message, (command.args or "").strip() if command else "")

    @router.message(F.text.strip().regexp(r"^[0-9]{6}$"))
    async def link_with_code(message: Message):
        await reply_to_pairing(message, message.text.strip())

    @router.message(F.text == WEB)
    @router.message(Command("web"))
    async def web(message: Message):
        url = await issue_link(state.db, state.settings.dashboard_base_url, message.from_user.id)
        if url is None:
            await message.answer("Веб-дашборд пока не настроен.")
            return
        button = InlineKeyboardButton(text="Открыть дашборд", url=url)
        await message.answer("Одноразовая ссылка действует 5 минут.",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))

    @router.message(Command("sync"))
    async def sync(message: Message):
        if message.from_user.id not in state.settings.admin_ids:
            return
        worker = state.sync_worker
        if not worker.configured:
            await message.answer("Источники каталогов не настроены.")
        elif worker.trigger():
            await message.answer("Обновление каталогов запущено.")
        else:
            await message.answer("Каталоги уже обновляются.")

    @router.message(F.text == PLAN)
    @router.message(Command("plan"))
    async def plan(message: Message):
        status = await plan_status(state, message.from_user.id)
        limits = "До 5 игр и 500 МиБ." if status.plan == "free" else "Без ограничений на игры, версии и объём аккаунта."
        await message.answer(plan_text(status) + "\n" + limits,
                             reply_markup=menu(status.plan == "admin",
                                               show_pro=bool(offers(state.settings)) and can_purchase(status)))
    return router
