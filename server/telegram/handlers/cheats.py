
from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from server.security import TITLE_PATTERN
from server.services.catalog import VERSION
from server.services.catalog import search as search_cheat_index
from server.telegram.keyboards import CHEATS


def build_cheats_router(state):
    router = Router()
    @router.message(F.text == CHEATS)
    @router.message(Command("cheats"))
    async def cheats(message: Message, command: CommandObject | None = None):
        args = (command.args or "").split() if command else []
        if (len(args) not in {1, 2} or not TITLE_PATTERN.fullmatch(args[0].upper())
                or (len(args) == 2 and not VERSION.fullmatch(args[1]))):
            await message.answer("Укажите /cheats CUSAxxxxx и при желании версию NN.NN. Для переноса файлов — /cheats port CUSAxxxxx NN.NN.")
            return
        results = await search_cheat_index(state.db, args[0].upper(),
                                           args[1] if len(args) == 2 else None, limit=12)
        if not results:
            await message.answer("В каталоге пока нет читов для этой игры.")
            return
        lines = []
        for result in results:
            if result["payload"]["fixture"]:
                status = "тестовый образец"
            elif result["status"] == "ready":
                status = "готовый чит"
            elif result["portable"]:
                status = "кандидат AOB"
            else:
                status = "кандидат, нужен AOB-образец"
            name = " ".join(result["cheat_name"].split())[:120]
            lines.append(f"{name} · {result['title_id']} {result['version']} · {status}")
        await message.answer("\n".join(lines))
    return router
