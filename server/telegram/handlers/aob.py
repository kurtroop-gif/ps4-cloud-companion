"""Interactive GoldHEN file porting in a private Telegram chat."""

import json
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, FSInputFile, Message

from server.cheat_indexer import MAX_FILE
from server.security import TITLE_PATTERN
from server.services.catalog import VERSION
from server.services.cheat_port import port_goldhen
from server.telegram.handlers.saves import button, markup

TELEGRAM_IMAGE = 20 * 1024**2
TTL = 300


@dataclass
class Draft:
    title: str
    version: str
    target_base: int
    source_base: int
    expires: float
    files: dict = field(default_factory=dict)


class BoundedFile:
    def __init__(self, stream, limit):
        self.stream, self.remaining = stream, limit

    def write(self, data):
        if len(data) > self.remaining:
            raise ValueError("Файл превышает допустимый размер.")
        self.remaining -= len(data)
        return self.stream.write(data)

    def flush(self):
        self.stream.flush()


def build_aob_router(state):
    router = Router(name="aob_port")
    drafts = {}

    def active(message):
        draft = drafts.get(message.from_user.id)
        return bool(draft and draft.expires > time.monotonic())

    @router.message(Command("cheats"), F.text.regexp(r"^/cheats(?:@\w+)?\s+port(?:\s|$)"))
    async def start(message: Message):
        args = message.text.split()[2:]
        try:
            title, version = args[:2]
            if (not TITLE_PATTERN.fullmatch(title.upper()) or not VERSION.fullmatch(version)
                    or len(args) > 4):
                raise ValueError
            bases = [int(value, 16) for value in args[2:]] + [0, 0]
            if any(not 0 <= base < 2**53 for base in bases):
                raise ValueError
        except ValueError:
            await message.answer("/cheats port CUSAxxxxx NN.NN [база_целевого_hex] [база_исходного_hex]")
            return
        now = time.monotonic()
        for owner in [owner for owner, draft in drafts.items() if draft.expires <= now]:
            drafts.pop(owner, None)
        if len(drafts) >= 128 and message.from_user.id not in drafts:
            await message.answer("Сейчас слишком много загрузок. Попробуйте позже.")
            return
        drafts[message.from_user.id] = Draft(title.upper(), version, bases[0], bases[1], now + TTL)
        await message.answer("Отправьте документом JSON GoldHEN, затем целевой eboot.bin или дамп. "
                             "Третьим файлом можно приложить исходный образ. Лимит Telegram — 20 МиБ на образ. "
                             "Для больших файлов откройте портер через /web.")

    @router.message(F.document, active)
    async def collect(message: Message):
        draft = drafts[message.from_user.id]
        doc = message.document
        name = (doc.file_name or "").lower()
        expected = next((item for item in ("json", "target", "source") if item not in draft.files), None)
        limit = MAX_FILE if expected == "json" else TELEGRAM_IMAGE
        valid_name = name.endswith(".json") if expected == "json" else name.endswith((".bin", ".elf", ".raw", ".dump"))
        if not expected or not valid_name or (doc.file_size is not None and doc.file_size > limit):
            await message.answer("Проверьте порядок, расширение и размер файлов. Для больших образов используйте /web.")
            return
        draft.files[expected] = doc.file_id
        if expected == "json":
            await message.answer("Отправьте целевой образ.")
        else:
            await message.answer("Можно запустить портер или добавить исходный образ.",
                                 reply_markup=markup([[button("Перенести и скачать", "aob:run")]]))

    @router.callback_query(F.data == "aob:run")
    async def run(query: CallbackQuery):
        owner = query.from_user.id
        draft = drafts.get(owner)
        if (not isinstance(query.message, Message) or not draft or draft.expires <= time.monotonic()
                or not {"json", "target"} <= draft.files.keys()):
            await query.answer("Загрузка отсутствует или истекла.", show_alert=True)
            return
        if not state.file_limits.consume(owner):
            await query.answer("Попробуйте через минуту.", show_alert=True)
            return
        drafts.pop(owner, None)
        await query.answer("Выполняю AOB-поиск.")
        try:
            async with state.aob_slot:
                with TemporaryDirectory(prefix="ps4cc-aob-tg-") as directory:
                    root = Path(directory)
                    for name, file_id in draft.files.items():
                        with (root / name).open("wb") as stream:
                            destination = BoundedFile(stream, MAX_FILE if name == "json" else TELEGRAM_IMAGE)
                            await query.bot.download(file_id, destination=destination, seek=False)
                    def process():
                        with ExitStack() as stack:
                            document, target = (stack.enter_context((root / name).open("rb")) for name in ("json", "target"))
                            source = stack.enter_context((root / "source").open("rb")) if "source" in draft.files else None
                            return port_goldhen(document, target, draft.title, draft.version, source=source,
                                                target_base=draft.target_base, source_base=draft.source_base)
                    result = await anyio.to_thread.run_sync(process)
                    lines = [
                        f"{row['name'][:72]} — {row['status']}"
                        + (f" · {row['warning']}" if "warning" in row else "")
                        for row in result["results"]
                    ]
                    if result["file"]:
                        output = root / f"{draft.title}_{draft.version}.json"
                        output.write_text(json.dumps(result["file"], ensure_ascii=False, indent=2), encoding="utf-8")
                        await query.message.answer_document(FSInputFile(output))
                    for start in range(0, len(lines), 8):
                        await query.message.answer("\n".join(lines[start:start + 8]), parse_mode=None)
        except (OSError, TelegramAPIError, ValueError):
            await query.message.answer("Не удалось перенести файл. Проверьте образ и JSON.")
    return router
