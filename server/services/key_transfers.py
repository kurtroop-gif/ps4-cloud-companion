"""One-device, expiring transport for replacing the key on PS4."""

import asyncio
import secrets
import time

from fastapi import HTTPException

from server.formats.archive_safety import SaveFormatError
from server.formats.ps4cs import recovery_key
from server.services.recovery_keys import find_console, seal_key, unseal_key

TTL = 900


def purpose(transfer_id):
    return b":transit:" + transfer_id.encode("ascii")


async def queue_key(state, owner, reference, raw):
    try:
        key = recovery_key(raw)
    except SaveFormatError:
        raise HTTPException(400, "Ключ должен содержать 64 шестнадцатеричных символа.") from None
    try:
        async with state.user_locks[owner]:
            row = await find_console(state, owner, reference)
            device = row["device_id"]
            transfer_id = secrets.token_hex(16)
            ciphertext = seal_key(state.settings, owner, device, key, purpose(transfer_id))
            now = int(time.time())
            if not await state.db.put_recovery_transfer(owner, device, transfer_id, ciphertext, now + TTL, now):
                raise HTTPException(409, "Сначала выгрузите или удалите облачную копию и дождитесь завершения текущей передачи.")
    finally:
        key[:] = bytes(len(key))


async def fetch_key(state, owner, device, token):
    row = await state.db.get_recovery_transfer(owner, device, token, int(time.time()))
    if not row:
        return None
    transfer_id = row["transfer_id"]
    key = unseal_key(state.settings, owner, device, row["encrypted_key"], purpose(transfer_id))
    try:
        return f"{transfer_id}\n{key.hex()}"
    finally:
        key[:] = bytes(len(key))


async def sweep_keys(db):
    while True:
        await db.expire_recovery_transfers(int(time.time()))
        await asyncio.sleep(5)
