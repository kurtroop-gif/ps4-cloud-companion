"""Interactive Telegram account administration."""

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from server.services.accounts import get_account, list_accounts, set_ban
from server.services.plans import change_plan
from server.telegram.keyboards import ADMIN, PLAN_LABELS

PAGE_SIZE = 10


def positive_id(value):
    if len(value) <= 19 and value.isascii() and value.isdigit():
        number = int(value)
        if 1 <= number < 2**63:
            return number
    return None


def render_account(row):
    target = row["telegram_id"]
    role = row["role"]
    blocked = row["is_banned"] and role != "admin"
    name = row["display_name"] or "Имя пока неизвестно"
    username = f" (@{row['username']})" if row["username"] else ""
    status = PLAN_LABELS[role] + (" · 🚫 Забанен" if blocked else "")
    text = (f"{target} · {name}{username}\n{status}\n"
            f"Консолей: {row['consoles']} · сейвов: {row['saves']} · игр: {row['games']}")
    if role == "admin":
        return text, None
    pro = "free" if row["plan"] == "pro" else "pro"
    change = InlineKeyboardButton(text="⬇️ Отключить Pro" if pro == "free" else "⭐ Назначить Pro",
                                  callback_data=f"admin:plan:{target}:{pro}")
    ban = InlineKeyboardButton(text="✅ Разбанить" if blocked else "🚫 Забанить",
                               callback_data=f"admin:ban:{target}:{int(not blocked)}")
    return text, InlineKeyboardMarkup(inline_keyboard=[[change, ban]])


def build_admin_router(state):
    router = Router(name="admin")

    async def page(message, number):
        accounts = await list_accounts(state, limit=PAGE_SIZE + 1, offset=(number - 1) * PAGE_SIZE)
        if not accounts:
            await message.answer("На этой странице нет пользователей.")
            return
        for row in accounts[:PAGE_SIZE]:
            text, markup = render_account(row)
            await message.answer(text, reply_markup=markup, parse_mode=None)
        navigation = []
        if number > 1:
            navigation.append(InlineKeyboardButton(text="Назад", callback_data=f"admin:page:{number - 1}"))
        if len(accounts) > PAGE_SIZE:
            navigation.append(InlineKeyboardButton(text="Дальше", callback_data=f"admin:page:{number + 1}"))
        if navigation:
            await message.answer(f"Пользователи · страница {number}",
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=[navigation]))

    @router.message(F.text == ADMIN)
    @router.message(Command("admin", "users"))
    async def users(message: Message, command: CommandObject | None = None):
        if message.from_user.id not in state.settings.admin_ids:
            return
        number = positive_id((command.args or "1").strip()) if command else 1
        if number is None or number > 10**8:
            await message.answer("Укажите /users [номер страницы].")
            return
        await page(message, number)

    async def change(admin, target, operation, value):
        if target == admin or target in state.settings.admin_ids:
            return "Действие недоступно для администратора."
        if operation == "plan":
            updated = await change_plan(state, target, value)
            success = f"План пользователя {target} обновлён: {value.capitalize()}."
        else:
            updated = await set_ban(state, target, value == "1")
            success = f"Пользователь {target} {'заблокирован' if value == '1' else 'разблокирован'}."
        return success if updated else "Пользователь не найден."

    @router.message(Command("setplan", "ban", "unban"))
    async def change_command(message: Message, command: CommandObject):
        admin = message.from_user.id
        if admin not in state.settings.admin_ids:
            return
        args = (command.args or "").split()
        target = positive_id(args[0]) if args else None
        if command.command == "setplan":
            if target is None or len(args) != 2 or args[1] not in {"free", "pro"}:
                await message.answer("Укажите /setplan <telegram_id> <free|pro>.")
                return
            result = await change(admin, target, "plan", args[1])
        else:
            if target is None or len(args) != 1:
                await message.answer(f"Укажите /{command.command} <telegram_id>.")
                return
            result = await change(admin, target, "ban", "1" if command.command == "ban" else "0")
        await message.answer(result)

    @router.callback_query(F.data.regexp(r"^admin:page:[1-9][0-9]{0,8}$"))
    async def page_callback(query: CallbackQuery):
        if query.from_user.id not in state.settings.admin_ids:
            await query.answer("Доступно только администраторам.", show_alert=True)
            return
        await query.answer()
        if isinstance(query.message, Message):
            await page(query.message, int(query.data.rsplit(":", 1)[1]))

    @router.callback_query(F.data.regexp(r"^admin:(?:plan:[0-9]{1,19}:(?:free|pro)|ban:[0-9]{1,19}:[01])$"))
    async def change_callback(query: CallbackQuery):
        admin = query.from_user.id
        if admin not in state.settings.admin_ids:
            await query.answer("Доступно только администраторам.", show_alert=True)
            return
        _, operation, identifier, value = query.data.split(":")
        target = positive_id(identifier)
        if target is None:
            await query.answer("Пользователь не найден.", show_alert=True)
            return
        result = await change(admin, target, operation, value)
        await query.answer(result)
        account = await get_account(state, target)
        if account and isinstance(query.message, Message):
            text, markup = render_account(account)
            if query.message.text != text or query.message.reply_markup != markup:
                try:
                    await query.message.edit_text(text, reply_markup=markup, parse_mode=None)
                except TelegramBadRequest as error:
                    if "message is not modified" not in error.message:
                        raise

    return router
