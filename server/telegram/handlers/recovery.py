"""Telegram recovery UI. Only a reply to a live prompt can submit a key."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ForceReply, FSInputFile, Message
from fastapi import HTTPException

from server.services.recovery import RECOVERY_KIT, encrypted_save, recover_save
from server.services.restore import restore_queued_message
from server.telegram.handlers.recovery_keys import escrow_keyboard
from server.telegram.handlers.saves import button, markup, pager, short

PAGE_SIZE = 8
ID = r"[0-9]{1,19}"
PROMPT_TTL = 300
MAX_PROMPTS = 1024


def build_recovery_router(state):
    router = Router(name="recovery")
    prompts = {}

    def get_prompt(message):
        target = message.reply_to_message
        draft = prompts.get(message.from_user.id)
        if draft and target and target.message_id == draft[1] and draft[0] > time.monotonic():
            return draft
        return None

    async def finish(message, owner, save_id, profile, action, key, *, use_stored=False):
        try:
            if not state.file_limits.consume(owner):
                raise HTTPException(429, "Слишком много операций. Повторите через минуту.")
            with TemporaryDirectory(prefix="companion-recovery-") as directory:
                path = Path(directory) / "output"
                result = await recover_save(state, owner, save_id, profile, action, key, path,
                                            use_stored=use_stored)
                if action == "queue":
                    _, title_id = result
                    await message.answer(restore_queued_message(title_id), parse_mode=None)
                else:
                    await message.answer_document(FSInputFile(path, filename=result))
        except HTTPException as exc:
            await message.answer(exc.detail)
        except (OSError, TelegramAPIError):
            await message.answer("Не удалось отправить результат переноса.")
        finally:
            key[:] = bytes(len(key))

    @router.message(Command("recovery"))
    async def kit(message: Message):
        await message.answer(RECOVERY_KIT, reply_markup=await escrow_keyboard(state, message.from_user.id))

    @router.callback_query(F.data == "recovery:kit")
    async def show_kit(query: CallbackQuery):
        await query.answer()
        if isinstance(query.message, Message):
            await query.message.answer(RECOVERY_KIT, reply_markup=await escrow_keyboard(state, query.from_user.id))

    @router.callback_query(F.data.regexp(rf"^recovery:p:{ID}:[0-9]{{1,6}}$"))
    async def profiles(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, _, save_id, page = query.data.split(":")
        owner = query.from_user.id
        try:
            await encrypted_save(state, owner, int(save_id))
        except HTTPException as exc:
            await query.answer(exc.detail, show_alert=True)
            return
        targets = [row for row in await state.db.targets(owner)
                   if row["account_id"] and row["account_id"] != "0000000000000000"]
        page = int(page)
        start = page * PAGE_SIZE
        if not targets[start:start + PAGE_SIZE]:
            await query.answer("Запустите игру на новой PS4, чтобы зарегистрировать Account ID.", show_alert=True)
            return
        rows = [[button(short(f"{row['console_name'] or 'PS4'} · {row['ps4_user_name']}", 45),
                        f'recovery:t:{save_id}:{row["id"]}')] for row in targets[start:start + PAGE_SIZE]]
        rows += pager(page, len(targets) > start + PAGE_SIZE, lambda n: f"recovery:p:{save_id}:{n}")
        await query.answer()
        if page:
            await query.message.edit_text("Выберите целевой профиль PS4.", reply_markup=markup(rows))
        else:
            await query.message.answer("Выберите целевой профиль PS4.", reply_markup=markup(rows))

    @router.callback_query(F.data.regexp(rf"^recovery:t:{ID}:{ID}$"))
    async def actions(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, _, save_id, profile = query.data.split(":")
        await query.answer()
        rows = [[button(label, f"recovery:{op}:{save_id}:{profile}")] for op, label in (
            ("z", "Скачать адаптированный ZIP"), ("q", "Адаптировать и отправить на PS4"),
            ("s", "Тот же PSN-аккаунт, перенос без ключа"),
            ("k", "Скачать ZIP с резервным ключом"), ("e", "В очередь с резервным ключом"),
        )]
        await query.message.edit_text(
            "Для очереди на новой PS4 должен быть установлен исходный save_key.", reply_markup=markup(rows)
        )

    @router.callback_query(F.data.regexp(rf"^recovery:[zqske]:{ID}:{ID}$"))
    async def start(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, action, save_id, profile = query.data.split(":")
        owner = query.from_user.id
        save_id, profile = int(save_id), int(profile)
        await query.answer()
        if action in {"s", "k", "e"}:
            await finish(query.message, owner, save_id, profile, "download" if action == "k" else "queue",
                         bytearray(), use_stored=action in {"k", "e"})
            return
        try:
            await encrypted_save(state, owner, save_id)
        except HTTPException as exc:
            await query.message.answer(exc.detail)
            return
        now = time.monotonic()
        for user in [user for user, draft in prompts.items() if draft[0] <= now]:
            prompts.pop(user, None)
        if len(prompts) >= MAX_PROMPTS and owner not in prompts:
            await query.message.answer("Повторите попытку через несколько минут.")
            return
        prompt = await query.message.answer(
            "Ответьте на это сообщение ключом исходной PS4 (64 hex-символа). "
            "Telegram получит сообщение с ключом. Бот удалит его перед обработкой. "
            "Для передачи ключа по HTTPS используйте веб-дашборд.",
            reply_markup=ForceReply(selective=True),
        )
        prompts[owner] = (now + PROMPT_TTL, prompt.message_id, save_id, profile,
                          "download" if action == "z" else "queue")

    @router.message(F.text, get_prompt)
    async def accept_key(message: Message):
        owner = message.from_user.id
        draft = get_prompt(message)
        if draft is None:
            return
        prompts.pop(owner, None)
        try:
            await message.delete()
        except TelegramAPIError:
            await message.answer("Не удалось удалить сообщение с ключом. Удалите его вручную и используйте /web.")
            return
        if len(message.text) != 64:
            await message.answer("Ключ должен содержать 64 шестнадцатеричных символа. Повторите перенос.")
            return
        _, _, save_id, profile, action = draft
        await finish(message, owner, save_id, profile, action, bytearray(message.text, "utf-8"))

    return router
