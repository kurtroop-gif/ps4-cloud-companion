"""Explicit recovery of a user's encrypted backup on a linked target."""

import anyio
from fastapi import HTTPException

from server.config import MAX_UPLOAD_SIZE
from server.formats.archive_safety import SaveFormatError
from server.formats.ps4cs import DecryptedSave, SealedSave, recovery_key
from server.formats.reregion import resign_archive
from server.services.adaptation import pending_account_hint
from server.services.recovery_keys import load_key
from server.services.restore import enqueue, publish_restore_package, valid_slot
from server.services.save_branch import save_path

RECOVERY_KIT = (
    "Recovery Kit\n"
    "Сохраните приватную копию save_key из /data/cloud_companion/config.ini "
    "в менеджере паролей или на зашифрованном носителе. После привязки новой PS4 "
    "впишите прежний save_key в её config.ini. Для того же PSN-аккаунта можно "
    "поставить исходный зашифрованный сейв в очередь без передачи ключа. "
    "При желании включите облачную копию ключа для своей PS4. Сервер сможет её расшифровать. "
    "Удаление копии также отключает её повторную загрузку. Без копии ключа старые сейвы недоступны."
)


async def encrypted_save(state, owner, save_id):
    if not 1 <= save_id < 2**63:
        raise HTTPException(404, "Сохранение не найдено.")
    row = await state.db.get_save(owner, save_id)
    if row is None or not row["filename"].endswith(".ps4cs"):
        raise HTTPException(404, "Облачное сохранение не найдено.")
    return row


def prepare_recovery(source, output, key, title, account, *, queue):
    with source.open("rb") as ciphertext, output.open("xb") as destination:
        archive = DecryptedSave(ciphertext, key)
        if archive.read(4) != b"SAV1":
            raise SaveFormatError("Неверный ключ или формат SAV1.")
        archive.seek(0)
        if queue:
            sealed = SealedSave(destination, key)
            info = resign_archive(archive, sealed, account, sav1=True, cloud_title=title)
            sealed.finish()
        else:
            info = resign_archive(archive, destination, account, cloud_title=title)
    return info


async def recover_save(state, owner, save_id, profile_id, action, key_input, output, *, use_stored=False):
    key = None
    try:
        if use_stored and key_input:
            raise HTTPException(400, "Выберите сохранённый ключ или введите ключ вручную.")
        if key_input:
            key = recovery_key(key_input)
        elif action != "queue" and not use_stored:
            raise HTTPException(400, "Для скачивания ZIP требуется ключ исходной консоли.")
        async with state.conversion_slots, state.user_locks[owner]:
            save = await encrypted_save(state, owner, save_id)
            target = next((row for row in await state.db.targets(owner) if row["id"] == profile_id), None)
            if target is None:
                raise HTTPException(404, "Целевой профиль не найден.")
            if not target["account_id"] or target["account_id"] == "0000000000000000":
                raise HTTPException(409, pending_account_hint())
            source = save_path(state.storage, owner, save)
            if not source.is_file():
                raise HTTPException(404, "Файл сохранения отсутствует.")
            device, profile, title = target["device_id"], target["ps4_user_id"], save["title_id"]
            if use_stored:
                key = await load_key(state, owner, save["source_device_id"])
            if key is None:
                origin = await state.db.saved_profile_account(owner, save_id)
                if not origin or origin["account_id"] != target["account_id"]:
                    raise HTTPException(409, "Для этого профиля требуется ключ исходной консоли.")
                job = await enqueue(state.db, device, profile, title, save["dir_name"], save_id=save_id)
                return job, title

            info = await anyio.to_thread.run_sync(
                lambda: prepare_recovery(source, output, key, title, target["account_id"], queue=action == "queue")
            )
            if output.stat().st_size > MAX_UPLOAD_SIZE:
                raise HTTPException(413, "Пакет превышает 30 МиБ.")
            if action == "download":
                return f"{title}_recovery.zip"
            slot = info["savedata_directory"] or save["dir_name"]
            if not valid_slot(slot) or (save["dir_name"] and slot != save["dir_name"]):
                raise HTTPException(409, "Имя слота не совпадает с метаданными сохранения.")
            job = await publish_restore_package(state, output, device, profile, title, slot, save_id=save_id)
            return job, title
    except SaveFormatError:
        # Parser exceptions can contain user-controlled paths. Never expose their contents.
        raise HTTPException(400, "Проверьте ключ. Сейв должен быть исправным контейнером PS4CS.") from None
    finally:
        if key is not None:
            key[:] = bytes(len(key))
