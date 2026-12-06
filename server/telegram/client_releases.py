import anyio
from aiogram.exceptions import TelegramAPIError


async def notify_update(bot, owner, version):
    if bot:
        try:
            with anyio.move_on_after(3):
                await bot.send_message(
                    owner,
                    f"🔄 Плагин PS4 обновлён до v{version} — новая версия применится при следующем запуске игры",
                    disable_notification=True,
                    parse_mode=None,
                )
        except TelegramAPIError:
            pass
