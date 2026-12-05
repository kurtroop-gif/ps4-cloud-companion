"""Telegram conversation for importing and adapting a PS4 save."""

import asyncio
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from fastapi import HTTPException

from server.formats.archive_safety import SaveFormatError, check_path
from server.services.accounts import ban_notice, is_banned
from server.services.adaptation import adapt_import, pack_loose_save, store_import
from server.telegram.keyboards import ADAPT

ADAPT_MENU = "📦 Загрузить сейв для адаптации"
MAX_BYTES = 20 * 1024**2
MAX_FILES = 32
DRAFT_TTL = 600
MAX_DRAFTS = 128
ALBUM_DELAY = 1.2


@dataclass
class Draft:
    expires: float
    files: dict = field(default_factory=dict)
    expected: int = 0
    album_timer: asyncio.TimerHandle | None = None
    album_id: str | None = None


class BoundedFile:
    def __init__(self, handle, remaining):
        self.handle = handle
        self.remaining = remaining

    def write(self, data):
        if len(data) > self.remaining:
            raise SaveFormatError("Telegram download exceeds its limit")
        self.remaining -= len(data)
        return self.handle.write(data)

    def flush(self):
        self.handle.flush()


def buttons(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(row) for row in rows])


def action(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def build_adapt_router(state):
    router = Router(name="adapt")
    drafts = {}

    def clear(owner):
        draft = drafts.pop(owner, None)
        if draft and draft.album_timer:
            draft.album_timer.cancel()
        return draft

    def current(owner):
        draft = drafts.get(owner)
        if draft and draft.expires <= time.monotonic():
            clear(owner)
            return None
        return draft

    async def card(message, owner, package):
        save = await state.db.get_import(owner, package)
        if not save:
            await message.answer("Импорт больше недоступен.")
            return
        profiles = await state.db.targets(owner)
        rows = [[action(f"🔄 Адаптировать под {p['ps4_user_name']} (ZIP)", f"adapt:zip:{package}:{p['id']}")]
                for p in profiles[:48]]
        if profiles:
            rows.append([action("📲 Отправить в очередь PS4", f"adapt:choose:{package}")])
        extra = "" if profiles else "\nПривяжи PS4, чтобы выбрать целевой профиль."
        name = save["game_name"] or save["title_id"]
        game = f"{name} ({save['title_id']})" if name != save["title_id"] else name
        await message.answer(
            f"Игра: {game}\nСлот: {save['slot'] or '—'}\nПодзаголовок: {save['subtitle'] or '—'}"
            f"\nИсходный Account ID: {save['account_id']}{extra}",
            reply_markup=buttons(*rows) if rows else None, parse_mode=None,
        )

    @router.message(Command("adapt"))
    @router.message(F.text.in_({ADAPT_MENU, ADAPT}))
    async def open_adapt(message: Message):
        owner = message.from_user.id
        for key in tuple(drafts):
            current(key)
        if current(owner) is None:
            if len(drafts) >= MAX_DRAFTS:
                await message.answer("Слишком много активных загрузок. Попробуй позже.")
                return
            drafts[owner] = Draft(expires=time.monotonic() + DRAFT_TTL)
        recent = await state.db.list_imports(owner, limit=8)
        rows = [[action(f"{item['game_name'] or item['title_id']} · {item['savedata_directory'] or 'сейв'}"[:64],
                        f"adapt:view:{item['id']}")] for item in recent]
        await message.answer("Отправь один ZIP или файлы сейва документами, всего до 20 МиБ. "
                             "После отдельных файлов нажми «Готово / Разобрать».",
                             reply_markup=buttons([action("Готово / Разобрать", "adapt:done")], *rows))

    async def accepts_document(message: Message):
        return current(message.from_user.id) is not None

    async def finalize(message, owner, draft):
        if drafts.get(owner) is not draft:
            return
        if not draft.files:
            await message.answer("Сначала отправь файлы сейва.")
            return
        clear(owner)
        if await is_banned(state, owner):
            await message.answer(ban_notice(state.settings), parse_mode=None)
            return
        try:
            async with state.conversion_slots:
                with TemporaryDirectory(prefix="companion-telegram-import-") as temporary:
                    directory = Path(temporary)
                    remaining = MAX_BYTES
                    files = []
                    for index, (name, file_id) in enumerate(draft.files.items()):
                        path = directory / str(index)
                        with path.open("wb") as stream:
                            output = BoundedFile(stream, remaining)
                            await message.bot.download(file_id, destination=output, seek=False)
                            remaining = output.remaining
                        files.append((name, path))
                    source = directory / "package.zip"
                    if len(files) == 1 and files[0][0].lower().endswith(".zip"):
                        source = files[0][1]
                    else:
                        def pack():
                            with ExitStack() as stack:
                                handles = [(name, stack.enter_context(path.open("rb"))) for name, path in files]
                                pack_loose_save(source, handles)
                        await anyio.to_thread.run_sync(pack)
                    result = await store_import(state, owner, source)
            await card(message, owner, result["id"])
        except HTTPException as exc:
            await message.answer(exc.detail)
        except (TelegramAPIError, OSError, SaveFormatError):
            await message.answer("Не удалось разобрать сейв. Проверь файлы и начни заново через /adapt.")

    async def finish_album(message, owner, draft):
        try:
            await finalize(message, owner, draft)
        except TelegramAPIError:
            pass

    @router.message(F.document, accepts_document)
    async def collect(message: Message):
        owner = message.from_user.id
        draft = current(owner)
        if draft is None:
            return
        if not state.file_limits.consume(owner):
            await message.answer("Слишком много операций с файлами. Попробуй через минуту.")
            return
        doc = message.document
        name = doc.file_name or ""
        if not name or name in draft.files or len(draft.files) == MAX_FILES:
            await message.answer("Нужно до 32 файлов с уникальными именами.")
            return
        size = doc.file_size or 0
        if draft.expected + size > MAX_BYTES:
            await message.answer("Пакет превышает 20 МиБ.")
            return
        is_zip = name.lower().endswith(".zip")
        try:
            check_path(name, container=is_zip)
        except SaveFormatError:
            await message.answer("Недопустимое имя или расширение файла.")
            return
        if draft.files and (is_zip or any(filename.lower().endswith(".zip") for filename in draft.files)):
            await message.answer("Отправь один ZIP или файлы одного сохранения.")
            return
        if draft.album_id and message.media_group_id != draft.album_id:
            await message.answer("Сначала дай боту разобрать текущую группу файлов.")
            return
        draft.files[name] = doc.file_id
        draft.expected += size
        draft.expires = time.monotonic() + DRAFT_TTL
        if message.media_group_id:
            draft.album_id = message.media_group_id
            if draft.album_timer:
                draft.album_timer.cancel()
            loop = asyncio.get_running_loop()
            draft.album_timer = loop.call_later(
                ALBUM_DELAY, lambda: loop.create_task(finish_album(message, owner, draft))
            )
        elif is_zip:
            await finalize(message, owner, draft)
        else:
            await message.answer(f"Файлов собрано: {len(draft.files)}.",
                                 reply_markup=buttons([action("Готово / Разобрать", "adapt:done")]))

    @router.callback_query(F.data == "adapt:done")
    async def done(query):
        owner = query.from_user.id
        draft = current(owner)
        await query.answer()
        if draft is None:
            await query.message.answer("Начни новую загрузку командой /adapt.")
        else:
            await finalize(query.message, owner, draft)

    @router.callback_query(F.data.regexp(r"^adapt:(view|choose):[0-9]{1,19}$"))
    async def choose(query):
        _, mode, package = query.data.split(":")
        owner = query.from_user.id
        if not await state.db.get_import(owner, int(package)):
            await query.answer("Импорт не найден.", show_alert=True)
            return
        await query.answer()
        if mode == "view":
            await card(query.message, owner, int(package))
        else:
            profiles = await state.db.targets(owner)
            if not profiles:
                await query.message.answer("Нет привязанных профилей PS4.")
                return
            await query.message.answer("Выбери профиль и консоль для восстановления в исходный слот.",
                reply_markup=buttons(*[[action(
                    f"📲 {p['ps4_user_name']} · {p['console_name'] or 'PS4'}",
                    f"adapt:queue:{package}:{p['id']}",
                )] for p in profiles[:48]]))

    @router.callback_query(F.data.regexp(r"^adapt:(zip|queue):[0-9]{1,19}:[0-9]{1,19}$"))
    async def apply(query):
        _, mode, package, profile = query.data.split(":")
        if not state.file_limits.consume(query.from_user.id):
            await query.answer("Слишком много операций с файлами. Попробуй через минуту.", show_alert=True)
            return
        await query.answer()
        try:
            with TemporaryDirectory(prefix="companion-telegram-adapt-") as temporary:
                output = Path(temporary) / "adapted.zip"
                result = await adapt_import(state, query.from_user.id, int(package), int(profile), output,
                                            queue=mode == "queue")
                if mode == "queue":
                    await query.message.answer("Сейв в очереди. Запусти нужную игру под выбранным профилем.")
                    return
                if output.stat().st_size > MAX_BYTES:
                    await query.message.answer("ZIP слишком большой для выдачи через бота. Скачай его в дашборде.")
                    return
                await query.message.answer_document(FSInputFile(output, filename=result))
            await query.message.answer(
                "1. Распакуй ZIP на USB, сохранив структуру папок.\n"
                "2. На PS4 открой Apollo Save Tool под целевым профилем, выбери сейв на USB "
                "и импортируй его на HDD.\n"
                "3. Для установки через плагин нажми «Отправить в очередь PS4» в карточке и запусти игру."
            )
        except HTTPException as exc:
            await query.message.answer(exc.detail)
        except (TelegramAPIError, OSError, SaveFormatError):
            await query.message.answer("Не удалось адаптировать или отправить пакет.")

    return router
