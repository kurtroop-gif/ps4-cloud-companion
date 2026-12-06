import asyncio
import logging
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary

from fastapi import FastAPI

from .api import auth, catalog, client_releases, devices, feedback, saves, sync
from .cheat_indexer import seed_rows
from .config import Settings
from .database import Database
from .region_indexer import refresh_regions
from .services.aob_workspaces import AobWorkspaces
from .services.key_transfers import sweep_keys
from .services.stars import offers
from .services.catalog_sync import SyncWorker
from .services.file_limits import FileRateLimit
from .web import adaptation, aob, install, recovery, routes
from .web import auth as web_auth

logger = logging.getLogger("uvicorn.error")


class UserLocks:
    def __init__(self):
        self.locks = WeakValueDictionary()

    def __getitem__(self, user_id: int) -> asyncio.Lock:
        lock = self.locks.get(user_id)
        if lock is None:
            lock = self.locks[user_id] = asyncio.Lock()
        return lock


def report_polling_exit(task):
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("Telegram polling stopped unexpectedly (%s)", type(error).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.load()
    state = app.state
    state.storage = settings.storage_path
    state.storage.mkdir(parents=True, exist_ok=True)
    state.user_locks = UserLocks()
    state.file_limits = FileRateLimit()
    state.upload_slots = asyncio.Semaphore(8)
    state.conversion_slots = asyncio.Semaphore(2)
    state.aob_slot = asyncio.Semaphore(1)
    state.aob_workspaces = AobWorkspaces()
    state.settings = settings
    state.pro_bot_url = None
    state.restore_notification_bot = None
    state.db = await Database.open(settings.db_path)
    state.sync_worker = SyncWorker(state.db, settings.title_regions_url, settings.cheats_url)
    bot = dispatcher = polling = sync_task = None
    key_gc = asyncio.create_task(sweep_keys(state.db))
    aob_gc = asyncio.create_task(state.aob_workspaces.sweep())
    try:
        await refresh_regions(state.db)
        await state.db.upsert_cheats(seed_rows(), overwrite=False)
        if state.sync_worker.configured:
            sync_task = asyncio.create_task(state.sync_worker.run())
        if settings.bot_token:
            from aiogram import Bot
            from aiogram.exceptions import TelegramAPIError

            from .telegram.keyboards import register_menu
            from .telegram.runtime import build_dispatcher, observe_polling

            bot = Bot(settings.bot_token)
            state.restore_notification_bot = bot
            bot.session.middleware(observe_polling())
            dispatcher = build_dispatcher(state)
            allowed_updates = dispatcher.resolve_used_update_types()
            logger.info("Starting Telegram polling task for updates: %s", ", ".join(allowed_updates))
            polling = asyncio.create_task(dispatcher.start_polling(
                bot, allowed_updates=allowed_updates, handle_signals=False, close_bot_session=False,
                tasks_concurrency_limit=8, tasks_shutdown_timeout=4,
            ))
            polling.add_done_callback(report_polling_exit)
            show_pro = bool(offers(settings))
            if show_pro:
                try:
                    identity = await bot.get_me(request_timeout=5)
                except TelegramAPIError as error:
                    logger.warning("Telegram bot identity unavailable (%s)", type(error).__name__)
                else:
                    if identity.username:
                        state.pro_bot_url = f"https://t.me/{identity.username}?start=pro"
            await register_menu(
                bot, settings.admin_ids, beta_donate_mode=settings.beta_donate_mode, show_pro=show_pro,
            )
        else:
            logger.warning("BOT_TOKEN is empty; Telegram polling is disabled")
        yield
    finally:
        try:
            if polling is not None and not polling.done():
                try:
                    await asyncio.wait_for(dispatcher.stop_polling(), timeout=5)
                except (RuntimeError, TimeoutError):
                    polling.cancel()
                await asyncio.gather(polling, return_exceptions=True)
        finally:
            try:
                if bot is not None:
                    await bot.session.close()
            finally:
                if sync_task is not None:
                    sync_task.cancel()
                    await asyncio.gather(sync_task, return_exceptions=True)
                key_gc.cancel()
                aob_gc.cancel()
                await asyncio.gather(key_gc, aob_gc, return_exceptions=True)
                await state.db.connection.close()


app = FastAPI(title="PS4 Cloud Companion", lifespan=lifespan)
for module in (auth, devices, saves, sync, catalog, client_releases, feedback, web_auth, routes, adaptation, recovery, aob, install):
    app.include_router(module.router)


@app.get("/health")
async def health():
    await app.state.db.one("SELECT 1", ())
    return {"status": "ok"}
