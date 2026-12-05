"""Shared storage and processing for imported PS4 save packages."""

import re
import secrets
import shutil
import zipfile

import anyio
from fastapi import HTTPException

from server.config import CHUNK_SIZE, MAX_UPLOAD_SIZE
from server.formats.archive_safety import (
    MAX_SAVE_ENTRIES,
    SaveFormatError,
    check_path,
    path_key,
)
from server.formats.reregion import convert_save, resign_archive
from server.models.devices import console_key
from server.services.restore import copy_path, publish_restore_package

MAX_IMPORTS = 20
SYSTEM_FILES = re.compile(r"(?:param\.sfo|keystone|[a-z0-9_]+\.png|sce_icon[0-9]+png[0-9]+)", re.I)
SYSTEM_PNG = {"icon0.png", "icon1.png", "pic0.png", "pic1.png"}


def pack_loose_save(output, files):
    entries = {}
    paths = set()
    for name, stream in files:
        check_path(name)
        if "/" not in name and SYSTEM_FILES.fullmatch(name) and (
            not name.lower().endswith(".png") or name.lower() in SYSTEM_PNG
        ):
            name = "sce_sys/" + name
        normalized = path_key(name)
        if normalized in paths or len(paths) >= MAX_SAVE_ENTRIES:
            raise SaveFormatError("Duplicate save path or too many files")
        paths.add(normalized)
        entries[name] = stream
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, source in entries.items():
            with archive.open(name, "w") as member:
                shutil.copyfileobj(source, member, CHUNK_SIZE)


def inspect_path(source):
    with source.open("rb") as handle:
        return resign_archive(handle)


def imported_path(state, owner, filename):
    folder = state.storage / str(owner) / "imports"
    return folder / filename


async def store_import(state, owner, source):
    info = await anyio.to_thread.run_sync(inspect_path, source)
    filename = secrets.token_hex(16) + ".zip"
    final = imported_path(state, owner, filename)
    with anyio.CancelScope(shield=True):
        async with state.db.transaction():
            if await state.db.import_count(owner) >= MAX_IMPORTS:
                raise HTTPException(409, f"Лимит импортированных пакетов: {MAX_IMPORTS}.")
            final.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                await anyio.to_thread.run_sync(copy_path, source, final)
                job_id = await state.db.add_import(owner, filename, info)
            except BaseException:
                final.unlink(missing_ok=True)
                raise
    return {**info, "id": job_id}


def public_target(row):
    return {"id": row["id"], "console_id": console_key(row["device_id"]),
            "console": row["console_name"] or "PS4", "name": row["ps4_user_name"]}


def output_name(save, profile):
    def safe(name):
        return re.sub(r"[^\w.-]+", "_", name).strip("._")[:40] or "save"

    return f"{save['title_id']}_{safe(save['slot'])}_{safe(profile['ps4_user_name'])}.zip"


def pending_account_hint():
    return ("Запусти любую игру на PS4 под этим профилем на 10 секунд, "
            "чтобы консоль передала твой Account ID, и нажми кнопку снова.")


async def adapt_import(state, owner, package, target, output, *, queue=False):
    save = await state.db.get_import(owner, package)
    row = next((profile for profile in await state.db.targets(owner) if profile["id"] == target), None)
    if not save or row is None:
        raise HTTPException(404, "Импорт или профиль не найден.")
    if not row["account_id"]:
        raise HTTPException(409, pending_account_hint())

    def process():
        with imported_path(state, owner, save["filename"]).open("rb") as source, output.open("wb") as dest:
            resign_archive(source, dest, row["account_id"], save["title_id"], sav1=queue)

    async with state.conversion_slots:
        await anyio.to_thread.run_sync(process)
        if output.stat().st_size > MAX_UPLOAD_SIZE:
            raise HTTPException(413, "Адаптированный пакет превышает 30 МиБ.")
        if not queue:
            return output_name(save, row)
        return await publish_restore_package(
            state, output, row["device_id"], row["ps4_user_id"], save["title_id"], save["slot"]
        )


def convert_zip(source, output, source_title, target):
    with source.open("rb") as stream, output.open("wb") as destination:
        convert_save(stream, destination, target, expected_source=source_title)
