"""Owner controls for optional recovery key escrow."""

from html import escape
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ForceReply, Message
from fastapi import HTTPException

from server.services.key_transfers import queue_key
from server.services.recovery_keys import escrow_devices, export_config, set_escrow
from server.telegram.handlers.saves import button, markup, pager, short

PAGE = 6
REFERENCE = r"[0-9a-f]{32}"


def recovery_controls():
    return markup([[button("🔑 Ключи восстановления", "escrow:list:0")]])


async def escrow_keyboard(state, owner, page=0):
    devices = await escrow_devices(state, owner)
    rows = []
    for device in devices[page * PAGE:(page + 1) * PAGE]:
        name = short(device["name"], 24) + " · " + device["id"][:4]
        reference = device["id"]
        rows.append([button(f"📲 Загрузить ключ на PS4 · {name}", f"escrow:send:{reference}")])
        if device["has_key"]:
            rows.extend([
                [button(f"🔑 Выгрузить ключ восстановления · {name}", f"escrow:export:{reference}")],
                [button(f"🗑 Удалить ключ с сервера · {name}", f"escrow:confirm:{reference}")],
            ])
        elif device["enabled"]:
            rows.append([button(f"🗑 Отключить резервирование · {name}", f"escrow:confirm:{reference}")])
        else:
            rows.append([button(f"☁️ Включить резервирование · {name}", f"escrow:enable:{reference}")])
    rows += pager(page, len(devices) > (page + 1) * PAGE, lambda n: f"escrow:list:{n}")
    return markup(rows)


def build_recovery_keys_router(state):
    router = Router(name="recovery_keys")
    prompts = {}

    def transfer_prompt(message):
        pending = prompts.get(message.from_user.id)
        return bool(pending and pending[0] > time.monotonic() and message.reply_to_message
                    and message.reply_to_message.message_id == pending[1])

    @router.callback_query(F.data.regexp(rf"^escrow:send:{REFERENCE}$"))
    async def prompt_transfer(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        now = time.monotonic()
        for owner in [owner for owner, pending in prompts.items() if pending[0] <= now]:
            prompts.pop(owner, None)
        if len(prompts) >= 1024 and query.from_user.id not in prompts:
            await query.answer("Повторите попытку позже.", show_alert=True)
            return
        await query.answer()
        prompt = await query.message.answer(
            "Ответьте на это сообщение ключом из 64 hex-символов. Бот сначала удалит сообщение. "
            "Передача заменит ключ на PS4. Старый конфиг сохранится на консоли. "
            "Если у целевой PS4 есть облачная копия, сначала выгрузите или удалите её.",
            reply_markup=ForceReply(selective=True),
        )
        prompts[query.from_user.id] = (now + 300, prompt.message_id, query.data.rsplit(":", 1)[-1])

    @router.message(F.text, transfer_prompt)
    async def accept_transfer(message: Message):
        pending = prompts.pop(message.from_user.id, None)
        if not pending:
            return
        try:
            await message.delete()
        except TelegramAPIError:
            await message.answer("Удалите сообщение с ключом вручную и используйте HTTPS-дашборд.")
            return
        if not state.file_limits.consume(message.from_user.id) or len(message.text) != 64:
            await message.answer("Проверьте длину ключа или повторите позже.")
            return
        raw = bytearray(message.text, "utf-8")
        try:
            await queue_key(state, message.from_user.id, pending[2], raw)
            await message.answer("Запустите игру на целевой PS4 в течение 15 минут.")
        except HTTPException as exc:
            await message.answer(exc.detail)
        finally:
            raw[:] = bytes(len(raw))


    @router.callback_query(F.data.regexp(r"^escrow:list:[0-9]{1,6}$"))
    async def listing(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        page = int(query.data.rsplit(":", 1)[-1])
        keyboard = await escrow_keyboard(state, query.from_user.id, page)
        await query.answer()
        await query.message.answer(
            "Облачная копия создаётся только с вашего разрешения. Сервер сможет её расшифровать. "
            "Если копия ещё не создана, запустите игру с обновлённым PRX по проверенному HTTPS."
            if keyboard else "Сначала привяжите консоль.",
            reply_markup=keyboard,
        )

    @router.callback_query(F.data.regexp(rf"^escrow:(enable|confirm|delete|export):{REFERENCE}$"))
    async def manage(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, action, reference = query.data.split(":")
        owner = query.from_user.id
        try:
            if action == "confirm":
                await query.answer()
                await query.message.answer(
                    "Удалить облачную копию и запретить повторную загрузку? "
                    "Сначала сохраните ключ в безопасном месте.",
                    reply_markup=markup([[button("Удалить и отключить", f"escrow:delete:{reference}")]]),
                )
                return
            if action == "export":
                if not state.file_limits.consume(owner):
                    raise HTTPException(429, "Попробуйте через минуту.")
                await query.answer()
                try:
                    async with export_config(state, owner, reference) as data:
                        await query.message.answer(
                            "Сохраните этот блок в «Избранное» Telegram или в менеджер паролей. "
                            "После отправки сервер удалит облачную копию.\n\n"
                            f"<pre>{escape(data)}</pre>", parse_mode="HTML", request_timeout=15,
                        )
                except TelegramAPIError:
                    await query.message.answer("Не удалось отправить резервную копию ключа.")
                except HTTPException as exc:
                    await query.message.answer(exc.detail)
                return
            await set_escrow(state, owner, reference, action == "enable")
            await query.answer()
            await query.message.answer(
                "Резервирование разрешено. Перезапустите игру с обновлённым PRX по проверенному HTTPS."
                if action == "enable" else
                "Облачная копия удалена. Повторная загрузка отключена до вашего разрешения.",
                reply_markup=recovery_controls(),
            )
        except HTTPException as exc:
            await query.answer(exc.detail, show_alert=True)

    return router
