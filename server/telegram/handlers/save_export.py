"""Private Telegram prompts for exporting an unchanged save."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ForceReply, FSInputFile, Message
from fastapi import HTTPException

from server.config import CHUNK_SIZE
from server.services.recovery import encrypted_save
from server.services.save_export import export_options, export_save
from server.telegram.handlers.saves import button, markup

PROMPT_TTL = 300
MAX_PROMPTS = 1024


def build_save_export_router(state):
    router = Router(name="save_export")
    prompts = {}

    async def finish(message, owner, save_id, raw_key, *, use_stored=False):
        try:
            if not state.file_limits.consume(owner):
                raise HTTPException(429, "Слишком много операций. Повторите через минуту.")
            with TemporaryDirectory(prefix="companion-clean-zip-") as directory:
                path = Path(directory) / "save.zip"
                filename = await export_save(state, owner, save_id, raw_key, path, use_stored=use_stored)
                await message.answer_document(FSInputFile(path, filename=filename, chunk_size=CHUNK_SIZE))
        except HTTPException as exc:
            await message.answer(exc.detail, parse_mode=None)
        except (OSError, TelegramAPIError):
            await message.answer("Не удалось отправить ZIP. Попробуйте скачать его через /web.")
        finally:
            raw_key[:] = bytes(len(raw_key))

    @router.callback_query(F.data.regexp(r"^export:(choose|manual|stored):[0-9]{1,19}$"))
    async def choose(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, action, save_id = query.data.split(":")
        owner, save_id = query.from_user.id, int(save_id)
        try:
            if action == "choose":
                options = await export_options(state, owner, save_id)
            else:
                await encrypted_save(state, owner, save_id)
        except HTTPException as exc:
            await query.answer(exc.detail, show_alert=True)
            return
        await query.answer()
        if action == "stored":
            await finish(query.message, owner, save_id, bytearray(), use_stored=True)
        elif action == "manual":
            now = time.monotonic()
            for user in [user for user, draft in prompts.items() if draft[0] <= now]:
                prompts.pop(user, None)
            if len(prompts) >= MAX_PROMPTS and owner not in prompts:
                await query.message.answer("Повторите попытку через несколько минут.")
                return
            prompt = await query.message.answer(
                "Ответьте на это сообщение ключом исходной PS4 (64 hex-символа). "
                "Telegram получит сообщение с ключом. Бот удалит его перед обработкой. "
                "Для передачи ключа по HTTPS откройте /web.",
                reply_markup=ForceReply(selective=True),
            )
            prompts[owner] = (now + PROMPT_TTL, prompt.message_id, save_id)
        else:
            rows = [[button("Ввести ключ вручную", f"export:manual:{save_id}")]]
            if options["has_stored_key"]:
                rows.insert(0, [button("Использовать облачный ключ и скачать", f"export:stored:{save_id}")])
            await query.message.answer("Выберите ключ исходной PS4.", reply_markup=markup(rows))

    def matches_prompt(message):
        draft = prompts.get(message.from_user.id)
        reply = message.reply_to_message
        return bool(draft and reply and reply.message_id == draft[1])

    @router.message(F.text, matches_prompt)
    async def accept_key(message: Message):
        owner = message.from_user.id
        expires, _, save_id = prompts.pop(owner)
        try:
            await message.delete()
        except TelegramAPIError:
            await message.answer("Не удалось удалить сообщение. Удалите его вручную и откройте /web.")
            return
        if expires <= time.monotonic():
            await message.answer("Запрос устарел. Откройте карточку сохранения снова.")
        elif len(message.text) != 64:
            await message.answer("Ключ должен содержать 64 шестнадцатеричных символа.")
        else:
            await finish(message, owner, save_id, bytearray(message.text, "utf-8"))

    return router
