"""Export an owned PS4CS backup without altering its files."""

import zipfile

import anyio
from fastapi import HTTPException

from server.formats.archive_safety import SaveFormatError, safe_attachment
from server.formats.ps4cs import DecryptedSave, recovery_key
from server.formats.sav1 import open_save
from server.formats.sfo import sfo_entries
from server.services.recovery import encrypted_save
from server.services.recovery_keys import escrow_available, load_key
from server.services.save_branch import save_path


async def export_options(state, owner, save_id):
    save = await encrypted_save(state, owner, save_id)
    if not escrow_available(state.settings):
        return {"has_stored_key": False}
    row = await state.db.read_recovery_key(owner, save["source_device_id"])
    return {"has_stored_key": bool(row and row["encrypted_recovery_key"])}


def write_clean_zip(source, output, key):
    with source.open("rb") as ciphertext:
        decrypted = DecryptedSave(ciphertext, key)
        with open_save(decrypted, cloud=True) as save:
            _, _, sfo = save.metadata(require_keystone=False, allow_root=True)
            sfo_entries(sfo)
            with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
                for name, entry in save.entries.items():
                    with archive.open(name, "w") as member:
                        save.copy(entry, member)


async def export_save(state, owner, save_id, raw_key, output, *, use_stored=False):
    key = None
    try:
        async with state.conversion_slots, state.user_locks[owner]:
            save = await encrypted_save(state, owner, save_id)
            if use_stored and raw_key:
                raise HTTPException(400, "Выберите облачный ключ или введите ключ вручную.")
            if use_stored:
                key = await load_key(state, owner, save["source_device_id"])
            else:
                key = recovery_key(raw_key)
            source = save_path(state.storage, owner, save)
            await anyio.to_thread.run_sync(write_clean_zip, source, output, key)
            return safe_attachment(f"{save['title_id']}_{save_id}_clean.zip")
    except SaveFormatError:
        raise HTTPException(400, "Проверьте ключ и целостность сохранения PS4CS.") from None
    except FileNotFoundError:
        raise HTTPException(404, "Файл сохранения отсутствует.") from None
    except OSError:
        raise HTTPException(500, "Не удалось подготовить ZIP.") from None
    finally:
        raw_key[:] = bytes(len(raw_key))
        if key is not None:
            key[:] = bytes(len(key))
