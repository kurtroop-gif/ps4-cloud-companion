"""Telegram navigation for the owner-scoped save library."""

import hashlib
from collections import Counter
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from fastapi import HTTPException

from server.models.devices import console_key
from server.models.saves import save_info
from server.services.library import grouped_library
from server.services.plans import effective_plan, game_limit
from server.services.restore import enqueue_cloud, restore_queued_message
from server.services.save_branch import (
    MAX_BRANCH_ENTRIES,
    BranchUnavailable,
    pack_save_branch,
    save_path,
)
from server.telegram.keyboards import SAVES

SAVE_PAGE = 5
MENU_PAGE = 10
BRANCH_KEY = r"[0-9a-f]{20}"
TITLE = r"CUSA[0-9]{5}"
PAGE = r"[0-9]{1,6}"
SAVE_ID = r"[0-9]{1,19}"
MISSING = "Эта ветка больше недоступна. Откройте /saves заново."


def button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def markup(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def pager(page, has_next, target):
    buttons = []
    if page:
        buttons.append(button("◀️", target(page - 1)))
    if has_next:
        buttons.append(button("▶️", target(page + 1)))
    return [buttons] if buttons else []


def short(value, limit):
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def branch_key(console_id, profile_id):
    return hashlib.sha256(f"{console_id}:{profile_id}".encode()).hexdigest()[:20]


async def load_branches(state, owner):
    limit = game_limit(await effective_plan(state, owner))
    consoles = await state.db.list_devices(owner)
    library = await grouped_library(state.db, owner, limit, consoles)
    return limit, {branch_key(console["id"], profile["id"]): (console, profile)
                   for console in library for profile in console["profiles"]}


def profiles_page(branches, page):
    names = Counter(profile["name"] for _, profile in branches.values())
    start = page * MENU_PAGE
    items = list(branches.items())
    rows = []
    for key, (console, profile) in items[start:start + MENU_PAGE]:
        games = profile["games"]
        name = short(profile["name"], 24)
        if names[profile["name"]] > 1:
            name += f" · {short(console['name'], 12)} {key[:4]}"
        unique = f"игр: {len(games)}, сейвов: {sum(game['save_count'] for game in games)}"
        rows.append([button(f"👤 {name} ({unique})", f"sv:p:{key}:0")])
    rows += pager(page, len(items) > start + MENU_PAGE, lambda n: f"sv:a:{n}")
    rows.append([button("Recovery Kit", "recovery:kit")])
    return ("Выберите аккаунт PS4." if items else "Сохранений и привязанных профилей пока нет."), markup(rows)


def games_page(profile, key, page):
    games = profile["games"]
    start = page * MENU_PAGE
    rows = [[button(f"🎮 {short(game['game_title'], 43)} ({game['title_id']}) · {game['save_count']}",
                    f"sv:g:{key}:{game['title_id']}:0:{page}")]
            for game in games[start:start + MENU_PAGE]]
    rows += pager(page, len(games) > start + MENU_PAGE, lambda n: f"sv:p:{key}:{n}")
    rows.append([button("⬅️ К аккаунтам", "sv:a:0")])
    title = f"Аккаунт: {escape(short(profile['name'], 100))}"
    return (title + ("\nВыберите игру." if games else "\nСохранений пока нет.")), markup(rows)


def saves_page(profile, game, key, page, game_page, rows):
    title = game["title_id"]
    names = [f"Аккаунт: {escape(short(profile['name'], 100))}",
             f"Игра: {escape(short(game['game_title'], 150))} ({title})"]
    keys = [[button("📦 Скачать всю ветку (ZIP)", f"sv:z:{key}:{title}")]]
    for serial, row in enumerate(rows[:SAVE_PAGE], start=page * SAVE_PAGE + 1):
        save = save_info(row)
        label = save["save_subtitle"] or save["dir_name"] or "Сохранение"
        date = row["created_at"][:16].replace("T", " ")
        names.append(f"{serial}. <b>{escape(short(label, 150))}</b>\n"
                     f"{escape(date)} UTC · {row['size'] / 1024:,.0f} КиБ")
        keys.append([button(f"⬇️ Скачать #{serial}", f"sv:d:{key}:{title}:{row['id']}"),
                     button(f"📲 На PS4 #{serial}", f"sv:r:{key}:{title}:{row['id']}")])
        if row["filename"].endswith(".ps4cs"):
            keys.append([button(f"📦 Скачать чистый ZIP #{serial}", f"export:choose:{row['id']}")])
            keys.append([button(f"Перенести #{serial} на другую PS4", f"recovery:p:{row['id']}:0")])
    keys += pager(page, len(rows) > SAVE_PAGE, lambda n: f"sv:g:{key}:{title}:{n}:{game_page}")
    keys.append([button("⬅️ К играм", f"sv:p:{key}:{game_page}")])
    return "\n\n".join(names), markup(keys)


async def edit(query, view):
    text, keyboard = view
    await query.answer()
    if isinstance(query.message, Message) and (query.message.text != text or query.message.reply_markup != keyboard):
        await query.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


async def resolve_scope(db, owner, console, profile):
    if console["id"] == "legacy":
        return None, profile["id"]
    devices = await db.source_devices(owner)
    for device in devices:
        if console_key(device["device_id"]) == console["id"]:
            return device["device_id"], profile["id"]
    return None


def build_saves_router(state):
    router = Router(name="saves")

    @router.message(Command("saves"))
    @router.message(F.text == SAVES)
    async def start(message: Message):
        _, branches = await load_branches(state, message.from_user.id)
        text, keyboard = profiles_page(branches, 0)
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")

    @router.callback_query(F.data.regexp(rf"^sv:a:{PAGE}$"))
    async def accounts(query: CallbackQuery):
        _, branches = await load_branches(state, query.from_user.id)
        await edit(query, profiles_page(branches, int(query.data.split(":")[2])))

    @router.callback_query(F.data.regexp(rf"^sv:p:{BRANCH_KEY}:{PAGE}$"))
    async def games(query: CallbackQuery):
        _, _, key, page = query.data.split(":")
        _, branches = await load_branches(state, query.from_user.id)
        if key not in branches:
            await query.answer(MISSING, show_alert=True)
            return
        await edit(query, games_page(branches[key][1], key, int(page)))

    async def selection(owner, key, title):
        limit, branches = await load_branches(state, owner)
        if key not in branches:
            return None
        console, profile = branches[key]
        game = next((game for game in profile["games"] if game["title_id"] == title), None)
        scope = await resolve_scope(state.db, owner, console, profile) if game else None
        return (limit, scope, profile, game) if scope is not None else None

    @router.callback_query(F.data.regexp(rf"^sv:g:{BRANCH_KEY}:{TITLE}:{PAGE}:{PAGE}$"))
    async def versions(query: CallbackQuery):
        _, _, key, title, page, games_page_index = query.data.split(":")
        owner = query.from_user.id
        picked = await selection(owner, key, title)
        if picked is None:
            await query.answer(MISSING, show_alert=True)
            return
        limit, scope, profile, game = picked
        page = int(page)
        rows = await state.db.list_saves(owner, SAVE_PAGE + 1, page * SAVE_PAGE, title_id=title,
                                         game_limit=limit, scope=scope)
        if not rows:
            await query.answer(MISSING, show_alert=True)
            return
        await edit(query, saves_page(profile, game, key, page, int(games_page_index), rows))

    @router.callback_query(F.data.regexp(rf"^sv:(?:z:{BRANCH_KEY}:{TITLE}|[dr]:{BRANCH_KEY}:{TITLE}:{SAVE_ID})$"))
    async def request_save(query: CallbackQuery):
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, operation, key, title, *ids = query.data.split(":")
        owner = query.from_user.id
        if not state.file_limits.consume(owner):
            await query.answer("Слишком много операций с файлами. Попробуйте через минуту.", show_alert=True)
            return
        save_id = int(ids[0]) if ids else None
        if save_id is not None and not 1 <= save_id < 2**63:
            await query.answer(MISSING, show_alert=True)
            return
        if operation == "z":
            await query.answer("Собираю ZIP.")
            try:
                async with state.conversion_slots:
                    with TemporaryDirectory(prefix="companion-branch-") as directory:
                        archive = Path(directory) / f"{title}.zip"
                        async with state.user_locks[owner]:
                            picked = await selection(owner, key, title)
                            if picked is None:
                                raise BranchUnavailable(MISSING)
                            limit, scope, _, game = picked
                            if game["save_count"] > MAX_BRANCH_ENTRIES:
                                raise BranchUnavailable("Ветка превышает лимит формата ZIP. Скачайте версии отдельно.")
                            rows = await state.db.list_saves(owner, title_id=title, game_limit=limit, scope=scope)
                            await anyio.to_thread.run_sync(pack_save_branch, archive, state.storage, owner, rows)
                        await query.message.answer_document(FSInputFile(archive, filename=f"{title}_branch.zip"))
            except BranchUnavailable as exc:
                await query.message.answer(str(exc))
            except (OSError, TelegramAPIError):
                await query.message.answer("Не удалось отправить ZIP. Попробуйте ещё раз.")
            return
        try:
            async with state.user_locks[owner]:
                picked = await selection(owner, key, title)
                if picked is None:
                    raise HTTPException(404, MISSING)
                limit, scope, _, _ = picked
                rows = await state.db.list_saves(owner, 1, title_id=title, game_limit=limit,
                                                 scope=scope, save_id=save_id)
                if not rows:
                    raise HTTPException(404, MISSING)
                if operation == "r":
                    _, title_id = await enqueue_cloud(state, owner, save_id)
                else:
                    path = save_path(state.storage, owner, rows[0])
                    if not path.is_file():
                        raise HTTPException(404, "Сохранение больше недоступно.")
                    await query.answer()
                    try:
                        await query.message.answer_document(FSInputFile(path, filename=f"{title}_{save_id}{path.suffix}"))
                    except TelegramAPIError:
                        await query.message.answer("Не удалось отправить сохранение. Попробуйте ещё раз.")
                    return
            await query.answer()
            await query.message.answer(restore_queued_message(title_id), parse_mode=None)
        except HTTPException as exc:
            await query.answer(exc.detail, show_alert=True)

    return router
