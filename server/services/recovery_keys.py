"""Opt-in recovery key escrow. Only ciphertext is passed to persistence."""

import secrets
from contextlib import asynccontextmanager

import anyio

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException

from server.models.devices import console_key
from server.services.network import dashboard_origin

AAD_VERSION = b"ps4cc/recovery/v1"


def escrow_available(settings):
    return len(settings.secret_key.encode()) >= 32


def cipher(settings, owner, device, purpose=b""):
    if not escrow_available(settings):
        raise HTTPException(503, "Резервирование ключей на сервере не настроено.")
    context = AAD_VERSION + b":" + str(owner).encode("ascii") + b":" + device.encode("ascii") + purpose
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=context).derive(settings.secret_key.encode())
    return AESGCM(key), context


def seal_key(settings, owner, device, key, purpose=b""):
    aead, context = cipher(settings, owner, device, purpose)
    nonce = secrets.token_bytes(12)
    return b"\x01" + nonce + aead.encrypt(nonce, key, context)


def unseal_key(settings, owner, device, sealed, purpose=b""):
    if len(sealed) != 61 or sealed[:1] != b"\x01":
        raise HTTPException(409, "Резервная копия ключа недоступна.")
    aead, context = cipher(settings, owner, device, purpose)
    try:
        return bytearray(aead.decrypt(sealed[1:13], sealed[13:], context))
    except InvalidTag:
        raise HTTPException(409, "Не удалось расшифровать резервную копию ключа.") from None


async def store_key(state, owner, device, token, key):
    ciphertext = seal_key(state.settings, owner, device, key)
    return await state.db.store_recovery_key(owner, device, token, ciphertext)


async def load_key(state, owner, device):
    row = await state.db.read_recovery_key(owner, device)
    sealed = row["encrypted_recovery_key"] if row else None
    if sealed is None:
        raise HTTPException(404, "Ключ этой консоли не сохранён на сервере.")
    return unseal_key(state.settings, owner, device, sealed)


async def find_console(state, owner, reference):
    row = await state.db.recovery_device(owner, reference)
    if row is None:
        raise HTTPException(404, "Консоль не найдена.")
    return row


async def set_escrow(state, owner, reference, enabled):
    if enabled and not escrow_available(state.settings):
        raise HTTPException(503, "Резервирование ключей на сервере не настроено.")
    async with state.user_locks[owner]:
        row = await find_console(state, owner, reference)
        if not await state.db.set_recovery_enabled(owner, row["device_id"], enabled):
            raise HTTPException(404, "Консоль не найдена.")


@asynccontextmanager
async def export_config(state, owner, reference):
    async with state.user_locks[owner]:
        row = await find_console(state, owner, reference)
        base = dashboard_origin(state.settings.dashboard_base_url)
        if not base or not base.startswith("https://"):
            raise HTTPException(409, "Сначала настройте публичный HTTPS-адрес.")
        key = await load_key(state, owner, row["device_id"])
        try:
            yield f"base_url={base}\nlegacy_tls=0\napi_token=\nsave_key={key.hex()}\n"
            with anyio.CancelScope(shield=True):
                await state.db.set_recovery_enabled(owner, row["device_id"], False)
        finally:
            key[:] = bytes(len(key))


async def escrow_devices(state, owner):
    return [{
        "id": console_key(row["device_id"])[:32],
        "name": row["console_name"] or "PS4",
        "enabled": bool(row["recovery_enabled"]),
        "has_key": bool(row["has_key"]),
    } for row in await state.db.recovery_devices(owner)]
