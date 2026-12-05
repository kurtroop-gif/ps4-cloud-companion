import logging
from html import escape

import aiosqlite
from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from server.security import CODE_PATTERN
from server.services.plans import plan_status
from server.services.recovery import RECOVERY_KIT
from server.services.stars import offers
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
    @router.message(Command("help"))
    async def welcome(message: Message):
        status = await plan_status(state, message.from_user.id)
        installer = escape(state.settings.dashboard_base_url + "/install")
        await message.answer(
            "<b>Cloud Companion для PS4</b>\n"
            "Фоновые облачные бэкапы с E2E-шифрованием AES-256-CTR. "
            "Смена региона и подготовка чужих сейвов к переподписи, AOB-портер читов GoldHEN "
            "и перенос прогресса на новую PS4.\n\n"
            "<b>Как начать</b>\n"
            f'1. Откройте <a href="{installer}">страницу установки</a> в браузере PS4. '
            "Скачайте PKG и установите его с USB через GoldHEN Package Installer.\n"
            "2. Запустите установщик, затем игру. Отправьте сюда <code>/link &lt;КОД&gt;</code> с экрана PS4.\n"
            "3. Откройте /recovery и сохраните резервную копию ключа.\n\n"
            "<b>Команды</b>\n"
            "/saves — сохранения · /web — дашборд\n"
            "/cheats — читы и AOB · /recovery — ключ\n"
            "/pro — покупка и продление Pro\n\n"
            f"<b>{escape(plan_text(status))}</b>",
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=menu(status.plan == "admin", show_pro=bool(offers(state.settings)) and can_purchase(status)),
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
