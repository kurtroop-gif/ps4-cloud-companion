"""Queue explicit restores to a linked device and local user."""

import re
import secrets
import shutil

import anyio
from fastapi import HTTPException

from server.config import CHUNK_SIZE
from server.db.restore_jobs import RestoreQueueFull, RestoreSlotQueued
from server.security import TITLE_PATTERN
from server.services.network import is_lan_ip

ENCRYPTED_PACKAGE_SUFFIX = ".ps4cs"

def restore_queued_message(title_id, details=""):
    heading = "📲 Сейв поставлен в очередь на PS4!"
    if details:
        heading += f"\n{details}"
    return (
        f"{heading}\n\nКак загрузить его на консоль:\n"
        f"1. Запустите на PS4 целевую игру ({title_id}).\n"
        "2. Подождите примерно 30–60 секунд на главном экране до уведомления Cloud Companion. "
        "Если во время записи PS4 покажет предупреждение CE-33108-5, нажмите OK и дождитесь "
        "уведомления о завершении записи.\n"
        "3. После уведомления полностью закройте игру (Options → Закрыть приложение) "
        "и запустите её заново. Сейв с иконкой появится в списке загрузки."
    )


SLOT = re.compile(r"[A-Za-z0-9_. -]{1,31}")


def require_restore_transport(request):
    if request.url.scheme == "https":
        return
    if (request.app.state.settings.allow_http_restore and request.client is not None
            and is_lan_ip(request.client.host) and is_lan_ip(request.url.hostname)):
        return
    raise HTTPException(403, "Для восстановления требуется HTTPS.")


def valid_slot(slot):
    return bool(slot and SLOT.fullmatch(slot) and slot not in {".", ".."})


async def enqueue(db, device, profile, title, slot, *, save_id=None, package=None):
    if not TITLE_PATTERN.fullmatch(title) or not valid_slot(slot):
        raise HTTPException(400, "Некорректная игра или имя слота.")
    try:
        return await db.add_restore_job(device, profile, title, slot, save_id, package)
    except RestoreQueueFull as exc:
        raise HTTPException(409, "Очередь восстановления заполнена.") from exc
    except RestoreSlotQueued as exc:
        raise HTTPException(409, "В этот слот уже запланировано восстановление.") from exc


async def enqueue_cloud(state, owner, save_id):
    if not 1 <= save_id < 2**63:
        raise HTTPException(404, "Сохранение не найдено.")
    save = await state.db.get_save(owner, save_id)
    if not save:
        raise HTTPException(404, "Сохранение не найдено.")
    target = await state.db.has_restore_profile(owner, save["source_device_id"], save["ps4_user_id"])
    if not target or not save["filename"].endswith(".ps4cs"):
        raise HTTPException(409, "У сохранения нет привязанного исходного профиля или ключа облачного формата.")
    job = await enqueue(state.db, save["source_device_id"], save["ps4_user_id"],
                        save["title_id"], save["dir_name"], save_id=save_id)
    return job, save["title_id"]


def copy_path(source, output):
    with source.open("rb") as incoming, output.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, CHUNK_SIZE)


async def publish_restore_package(state, output, device, profile, title, slot, *, save_id=None, encrypted=False):
    folder = state.storage / ".restore"
    folder.mkdir(mode=0o700, exist_ok=True)
    filename = secrets.token_hex(16) + (ENCRYPTED_PACKAGE_SUFFIX if encrypted else "")
    final = folder / filename
    with anyio.CancelScope(shield=True):
        try:
            await anyio.to_thread.run_sync(copy_path, output, final)
            return await enqueue(state.db, device, profile, title, slot, save_id=save_id, package=filename)
        except BaseException:
            final.unlink(missing_ok=True)
            raise
