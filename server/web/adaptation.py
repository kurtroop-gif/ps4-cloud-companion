from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import anyio
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.formparsers import MultiPartException
from starlette.requests import ClientDisconnect

from server.api.file_response import TemporaryZipResponse
from server.config import MAX_UPLOAD_SIZE
from server.formats.archive_safety import SaveFormatError
from server.formats.reregion import donor_keystone, resign_archive
from server.security import TITLE_PATTERN
from server.services.adaptation import (
    MAX_IMPORTS,
    adapt_import,
    adaptation_titles,
    convert_zip,
    public_target,
    queue_adaptation,
    queued_message,
    selected_title,
    store_import,
    stored_key_available,
)
from server.services.file_limits import limit_http_files
from server.web.auth import WebUser

from server.web.upload_inputs import bounded_resign_body, write_resign_input

router = APIRouter()


@router.post("/dashboard/api/convert", response_class=FileResponse)
async def convert(request: Request, source_title: str, target: str, user_id: WebUser):
    limit_http_files(request, user_id)
    if not TITLE_PATTERN.fullmatch(source_title) or not TITLE_PATTERN.fullmatch(target):
        raise HTTPException(400, "Укажите корректные TitleID.")
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Передайте ZIP как application/octet-stream.")
    state = request.app.state
    _, regions = await state.db.title_regions(source_title)
    if not any(row["title_id"] == target for row in regions):
        raise HTTPException(400, "Целевой регион отсутствует в каталоге этой игры.")
    directory = TemporaryDirectory(prefix="companion-web-")
    work = Path(directory.name)
    try:
        async with state.conversion_slots:
            source = work / "source.zip"
            output = work / "converted.zip"
            try:
                with anyio.fail_after(120):
                    async with await anyio.open_file(source, "wb") as stream:
                        async for data in bounded_resign_body(request):
                            await stream.write(data)
            except TimeoutError as exc:
                raise HTTPException(408, "Время загрузки истекло.") from exc
            async with await anyio.open_file(source, "rb") as stream:
                if await stream.read(4) != b"PK\x03\x04":
                    raise SaveFormatError("Expected a ZIP")
            await anyio.to_thread.run_sync(convert_zip, source, output, source_title, target)
            if output.stat().st_size > MAX_UPLOAD_SIZE:
                raise HTTPException(413, "Результат превышает 30 МиБ.")
            source.unlink()
        return TemporaryZipResponse(output, directory, target)
    except (SaveFormatError, ClientDisconnect) as exc:
        directory.cleanup()
        raise HTTPException(400, "Не удалось прочитать ZIP или TitleID исходного сейва не совпадает.") from exc
    except BaseException:
        directory.cleanup()
        raise

def queue_key(request):
    if request.url.scheme != "https":
        raise HTTPException(403, "Для передачи ключа требуется HTTPS.")
    value = request.headers.get("x-save-key", "")
    if value and (len(value) != 64 or not value.isascii()):
        raise HTTPException(400, "Ключ должен содержать 64 шестнадцатеричных символа.")
    return {"key_input": value.encode("ascii"), "use_stored": request.headers.get("x-use-recovery-kit") == "1"}


@router.get("/dashboard/api/adaptation/key-options")
async def key_options(request: Request, response: Response, user_id: WebUser,
                      console: str = "", profile: int = 0, target: int = 0):
    state = request.app.state
    if target:
        row = next((row for row in await state.db.targets(user_id) if row["id"] == target), None)
    else:
        row = await state.db.profile_target(user_id, console, profile)
    if row is None:
        raise HTTPException(404, "Целевой профиль не найден.")
    response.headers["Cache-Control"] = "no-store"
    return {"has_stored_key": await stored_key_available(state, user_id, row["device_id"])}


@router.post("/dashboard/api/resign")
async def resign(request: Request, user_id: WebUser, action: Literal["inspect", "download", "queue"],
                 console: str = "", profile: int = 0, target: str = ""):
    limit_http_files(request, user_id)
    state = request.app.state
    key = queue_key(request) if action == "queue" else {}
    directory = TemporaryDirectory(prefix="companion-resign-")
    keep = False
    try:
        selected = await state.db.profile_target(user_id, console, profile) if action != "inspect" else None
        if action != "inspect" and (
            not selected or not selected["account_id"] or selected["account_id"] == "0000000000000000"
        ):
            raise HTTPException(409, "Сначала запустите плагин под целевым профилем для регистрации Account ID.")
        async with state.conversion_slots:
            source = Path(directory.name) / "input.zip"
            await write_resign_input(request, source)

            def process(output=None, account=None, title=None, donors=()):
                with source.open("rb") as incoming:
                    if output is None:
                        return resign_archive(incoming)
                    keystone = None
                    for donor in donors:
                        try:
                            with donor.open("rb") as stream:
                                keystone = donor_keystone(stream, title)
                            break
                        except (OSError, SaveFormatError):
                            continue
                    with output.open("wb") as outgoing:
                        return resign_archive(incoming, outgoing, account, title,
                                              keystone=keystone)

            info = await anyio.to_thread.run_sync(process)
            if action == "inspect":
                return info
            title = await selected_title(state.db, info["title_id"], target)
            output = Path(directory.name) / "output"
            if action == "queue":
                result = await queue_adaptation(state, user_id, source, output, selected, title,
                                               info["savedata_directory"], **key)
                return {**result, "message": queued_message(result)}
            rows = await state.db.donor_saves(user_id, title)
            donors = [state.storage / str(user_id) / title / row["filename"] for row in rows]
            await anyio.to_thread.run_sync(process, output, selected["account_id"], title, donors)
            if output.stat().st_size > MAX_UPLOAD_SIZE:
                raise HTTPException(413, "Пакет превышает 30 МиБ.")
            keep = True
            return TemporaryZipResponse(output, directory, title)
    except MultiPartException as exc:
        raise HTTPException(400, str(exc)) from exc
    except (SaveFormatError, ClientDisconnect) as exc:
        raise HTTPException(400, "Не удалось обработать ZIP или отдельные файлы сохранения.") from exc
    finally:
        if not keep:
            directory.cleanup()



@router.get("/dashboard/api/imports")
async def imports(request: Request, response: Response, user_id: WebUser):
    db = request.app.state.db
    response.headers["Cache-Control"] = "no-store"
    packages = await db.list_imports(user_id, limit=MAX_IMPORTS)
    titles = {title: await adaptation_titles(db, title) for title in {row["title_id"] for row in packages}}
    return {"imports": packages, "titles": titles,
            "targets": [public_target(row) for row in await db.targets(user_id)]}


@router.post("/dashboard/api/imports", status_code=201)
async def import_save(request: Request, user_id: WebUser):
    limit_http_files(request, user_id)
    state = request.app.state
    try:
        with TemporaryDirectory(prefix="companion-import-") as directory:
            source = Path(directory) / "source.zip"
            async with state.conversion_slots:
                await write_resign_input(request, source)
                return await store_import(state, user_id, source)
    except MultiPartException as exc:
        raise HTTPException(400, str(exc)) from exc
    except (SaveFormatError, ClientDisconnect) as exc:
        raise HTTPException(400, "Не удалось прочитать пакет сохранения.") from exc


@router.post("/dashboard/api/imports/{package}/adapt")
async def adapt_saved_import(request: Request, user_id: WebUser, package: int, profile: int,
                             action: Literal["download", "queue"] = "download", target: str = ""):
    limit_http_files(request, user_id)
    key = queue_key(request) if action == "queue" else {}
    directory = TemporaryDirectory(prefix="companion-adapt-")
    output = Path(directory.name) / "adapted"
    keep = False
    try:
        result = await adapt_import(request.app.state, user_id, package, profile, output,
                                    title=target, queue=action == "queue", **key)
        if action == "queue":
            return {**result, "message": queued_message(result)}
        keep = True
        return TemporaryZipResponse(output, directory, "adapted", filename=result)
    except (SaveFormatError, FileNotFoundError) as exc:
        raise HTTPException(400, "Пакет сохранения недоступен или повреждён.") from exc
    finally:
        if not keep:
            directory.cleanup()
