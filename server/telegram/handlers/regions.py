import asyncio
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from server.config import MAX_UPLOAD_SIZE
from server.formats.archive_safety import SaveFormatError, check_path
from server.formats.reregion import inspect_save
from server.security import ZIP_MAGIC
from server.services.adaptation import convert_zip

MAX_TELEGRAM_ZIP = 20 * 1024**2
OFFER_TTL = 600
MAX_OFFERS = 128


class BoundedDownload:
    def __init__(self, stream):
        self.stream = stream
        self.size = 0

    def write(self, chunk):
        self.size += len(chunk)
        if self.size > MAX_TELEGRAM_ZIP:
            raise SaveFormatError("Telegram ZIP size limit exceeded")
        return self.stream.write(chunk)

    def flush(self):
        self.stream.flush()


async def download_zip(bot, file_id, path):
    with path.open("wb") as stream:
        await bot.download(file_id, destination=BoundedDownload(stream), seek=False)
    with path.open("rb") as stream:
        if stream.read(4) != ZIP_MAGIC:
            raise SaveFormatError("Expected a ZIP archive")


def inspect_file(path):
    with path.open("rb") as source:
        return inspect_save(source)





def build_region_router(state):
    router = Router()
    offers = OrderedDict()
    region_slots = asyncio.Semaphore(2)

    @router.message(F.document)
    async def offer_regions(message: Message):
        document = message.document
        if not (document.file_name or "").lower().endswith(".zip"):
            return
        if not state.file_limits.consume(message.from_user.id):
            await message.answer("Слишком много операций с файлами. Попробуй через минуту.")
            return
        try:
            check_path(document.file_name, container=True)
        except SaveFormatError:
            await message.answer("Недопустимое имя ZIP.")
            return
        if document.file_size is not None and document.file_size > MAX_TELEGRAM_ZIP:
            await message.answer("Для конвертации отправьте ZIP размером до 20 МиБ.")
            return
        async with region_slots:
            try:
                with TemporaryDirectory(prefix="companion-region-") as directory:
                    path = Path(directory) / "source.zip"
                    await download_zip(message.bot, document.file_id, path)
                    title_id = await anyio.to_thread.run_sync(inspect_file, path)
            except (SaveFormatError, TelegramAPIError, OSError):
                await message.answer("Не удалось прочитать ZIP. Нужен сейв с sce_sys/param.sfo и keystone.")
                return

        _, regions = await state.db.title_regions(title_id)
        if not regions:
            await message.answer(f"Для {title_id} в каталоге пока нет других регионов.")
            return
        key = secrets.token_urlsafe(9)
        now = time.monotonic()
        while offers and next(iter(offers.values()))[0] <= now:
            offers.popitem(last=False)
        if len(offers) >= MAX_OFFERS:
            offers.popitem(last=False)
        offers[key] = now + OFFER_TTL, message.from_user.id, document.file_id, title_id
        buttons = [[InlineKeyboardButton(text=f"{row['region']} · {row['title_id']}",
                                         callback_data=f"region:{key}:{row['title_id']}")]
                   for row in regions[:30]]
        await message.answer(f"Сейв {title_id}. Выберите целевой регион.",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

    @router.callback_query(F.data.regexp(r"^region:[A-Za-z0-9_-]{12}:CUSA[0-9]{5}$"))
    async def change_region(query: CallbackQuery):
        _, key, target = query.data.split(":")
        offer = offers.get(key)
        user_id = query.from_user.id
        if not isinstance(query.message, Message) or query.message.chat.id != user_id:
            await query.answer()
            return
        if offer is None or offer[1] != user_id or offer[0] <= time.monotonic():
            await query.answer("Выбор недоступен. Отправьте ZIP ещё раз.", show_alert=True)
            return
        if not state.file_limits.consume(user_id):
            await query.answer("Слишком много операций с файлами. Попробуй через минуту.", show_alert=True)
            return
        _, _, file_id, source_title = offer
        _, regions = await state.db.title_regions(source_title)
        if not any(row["title_id"] == target for row in regions) or offers.pop(key, None) is None:
            await query.answer("Этот вариант недоступен.", show_alert=True)
            return
        await query.answer("Конвертирую сохранение.")
        async with region_slots:
            try:
                with TemporaryDirectory(prefix="companion-region-") as directory:
                    source = Path(directory) / "source.zip"
                    output = Path(directory) / f"{target}.zip"
                    await download_zip(query.bot, file_id, source)
                    await anyio.to_thread.run_sync(convert_zip, source, output, source_title, target)
                    if output.stat().st_size > MAX_UPLOAD_SIZE:
                        raise SaveFormatError("Converted ZIP is too large")
                    await query.message.answer_document(
                        FSInputFile(output),
                        caption="TitleID изменён. Для установки может потребоваться подпись на консоли.",
                    )
            except (SaveFormatError, TelegramAPIError, OSError):
                await query.message.answer("Не удалось конвертировать сейв. Отправьте ZIP ещё раз.")
    return router
