import asyncio
import logging
import secrets
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from fastapi import HTTPException, Request
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from starlette.requests import ClientDisconnect

from server.config import CHUNK_SIZE, MAX_UPLOAD_SIZE
from server.formats.archive_safety import (
    SaveFormatError,
    check_path,
    validate_zip,
)
from server.models.saves import GameLimitReached, save_info
from server.schemas.saves import upload_metadata
from server.security import PS4_MAGIC, TITLE_PATTERN, ZIP_MAGIC
from server.services.accounts import require_access
from server.services.file_limits import limit_http_files
from server.services.plans import effective_plan
from server.services.quotas import remaining_upload

logger = logging.getLogger(__name__)
FORM_FIELDS = {"title_id", "game_name", "metadata", "game_title", "save_subtitle", "dir_name", "ps4_user_id", "ps4_user_name"}


class UploadBody:
    def __init__(self, remaining: int):
        self.remaining = remaining
        self.pending = bytearray()
        self.size = 0
        self.magic = b""
        self.fields: dict[str, str] = {}
        self.part = ""
        self.field = bytearray()
        self.header_name = bytearray()
        self.header_value = bytearray()
        self.file_seen = False
        self.ended = False

    def file_data(self, data: bytes):
        self.size += len(data)
        if not self.magic:
            for magic in (PS4_MAGIC, ZIP_MAGIC):
                prefix = (self.pending + data[: len(PS4_MAGIC)])[: len(magic)]
                if prefix == magic:
                    self.magic = magic
                    break
                if magic.startswith(prefix):
                    break
            else:
                raise HTTPException(400, "Unsupported save header")
        if self.size > MAX_UPLOAD_SIZE:
            raise HTTPException(413, "Save exceeds 30 MiB")
        if self.size > self.remaining:
            raise HTTPException(413, "Account storage quota exceeded")
        self.pending.extend(data)

    def part_begin(self):
        self.part = ""
        self.field.clear()

    def append_header(self, target: bytearray, data: bytes, start: int, end: int):
        if len(self.header_name) + len(self.header_value) + end - start > 4096:
            raise HTTPException(400, "Multipart header too large")
        target.extend(data[start:end])

    def header_field_data(self, data: bytes, start: int, end: int):
        self.append_header(self.header_name, data, start, end)

    def header_value_data(self, data: bytes, start: int, end: int):
        self.append_header(self.header_value, data, start, end)

    def header_end(self):
        name, value = bytes(self.header_name), bytes(self.header_value)
        self.header_name.clear()
        self.header_value.clear()
        if name.lower() == b"content-disposition":
            disposition, options = parse_options_header(value)
            if disposition != b"form-data" or self.part:
                raise HTTPException(400, "Invalid multipart disposition")
            self.part = options.get(b"name", b"").decode("ascii", errors="replace")
            filename = options.get(b"filename")
            if self.part == "file" and filename:
                try:
                    name = filename.decode("utf-8")
                    check_path(name, container=name.lower().endswith(".zip"))
                except (UnicodeError, SaveFormatError) as exc:
                    raise HTTPException(400, "Unsafe upload filename") from exc

    def headers_finished(self):
        if self.part == "file" and not self.file_seen:
            self.file_seen = True
        elif self.part not in FORM_FIELDS or self.part in self.fields:
            raise HTTPException(400, "Unexpected or duplicate multipart field")

    def part_data(self, data: bytes, start: int, end: int):
        if self.part == "file":
            self.file_data(data[start:end])
        else:
            limit = 4096 if self.part == "metadata" else 1024
            if len(self.field) + end - start > limit:
                raise HTTPException(400, "Multipart field too large")
            self.field.extend(data[start:end])

    def part_end(self):
        if self.part in FORM_FIELDS:
            try:
                self.fields[self.part] = self.field.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise HTTPException(400, "Form fields must be UTF-8") from exc

    def end(self):
        self.ended = True

    def multipart_parser(self, boundary: bytes):
        if not 1 <= len(boundary) <= 70 or not boundary.isascii():
            raise HTTPException(400, "Invalid multipart boundary")
        return MultipartParser(boundary, {
            "on_part_begin": self.part_begin,
            "on_header_field": self.header_field_data,
            "on_header_value": self.header_value_data,
            "on_header_end": self.header_end,
            "on_headers_finished": self.headers_finished,
            "on_part_data": self.part_data,
            "on_part_end": self.part_end,
            "on_end": self.end,
        })

    async def read(self, request: Request, output):
        mime, options = parse_options_header(request.headers.get("content-type", ""))
        parser = None
        if mime == b"multipart/form-data":
            parser = self.multipart_parser(options.get(b"boundary", b""))
        elif mime not in (b"", b"application/octet-stream", b"application/zip"):
            raise HTTPException(415, "Unsupported content type")

        body_size = 0
        async for incoming in request.stream():
            body_size += len(incoming)
            if body_size > MAX_UPLOAD_SIZE:
                raise HTTPException(413, "Request exceeds 30 MiB")
            for start in range(0, len(incoming), CHUNK_SIZE):
                chunk = incoming[start:start + CHUNK_SIZE]
                if parser:
                    try:
                        parser.write(chunk)
                    except MultipartParseError as exc:
                        raise HTTPException(400, "Malformed multipart request") from exc
                else:
                    self.file_data(chunk)
                if self.magic and self.pending:
                    await output.write(self.pending)
                    self.pending.clear()

        if parser and (not self.ended or not self.file_seen):
            raise HTTPException(400, "Incomplete multipart upload")
        if not self.magic:
            raise HTTPException(400, "Missing or incomplete save header")


async def store_upload(request, device, title_id, game_name, metadata):
    state = request.app.state
    db = state.db
    user_id = device["telegram_id"]
    user_dir = state.storage / str(user_id)
    limit_http_files(request, user_id)
    final_path = None
    committed = False

    async with state.user_locks[user_id], state.upload_slots:
        await require_access(state, user_id)
        plan = await effective_plan(state, user_id)
        remaining = await remaining_upload(db, user_id, plan)
        if remaining <= 0:
            raise HTTPException(413, "Account storage quota exceeded")
        body = UploadBody(remaining)
        user_dir.mkdir(parents=True, exist_ok=True)
        stage = TemporaryDirectory(prefix=".upload-", dir=user_dir)
        temporary = Path(stage.name) / "save.part"
        try:
            with anyio.fail_after(120):
                async with await anyio.open_file(temporary, "xb") as output:
                    await body.read(request, output)

            if title_id is None:
                title_id = body.fields.get("title_id")
            if game_name is None:
                game_name = body.fields.get("game_name")
            if not TITLE_PATTERN.fullmatch(title_id or ""):
                raise HTTPException(400, "title_id must match CUSAxxxxx")
            labels = upload_metadata(metadata if metadata is not None else body.fields.get("metadata"), body.fields)
            game_name = (game_name or labels.game_title or "").strip()
            if not 1 <= len(game_name) <= 200:
                raise HTTPException(400, "game_name must contain 1 to 200 characters")

            extension = ".ps4cs"
            if body.magic == ZIP_MAGIC:
                try:
                    await anyio.to_thread.run_sync(validate_zip, temporary, body.size)
                except (zipfile.BadZipFile, NotImplementedError, UnicodeError) as exc:
                    raise HTTPException(400, "Invalid or unsafe ZIP archive") from exc
                extension = ".zip"

            directory = user_dir / title_id
            directory.mkdir(exist_ok=True)
            final_path = directory / f"{secrets.token_hex(16)}{extension}"
            temporary.replace(final_path)
            registration = asyncio.create_task(
                db.add_save(user_id, title_id, game_name, final_path.name, body.size,
                            free=plan == "free", source_device_id=device["device_id"],
                            **labels.model_dump())
            )
            try:
                saved, evicted = await asyncio.shield(registration)
            except asyncio.CancelledError:
                saved, evicted = await registration
                committed = True
                remove_evicted(user_dir, evicted)
                raise
            committed = True
            remove_evicted(user_dir, evicted)
            return save_info(saved)
        except GameLimitReached as exc:
            raise HTTPException(409, "Лимит Free: пять игр. Если все пять защищены, открепите одну. Если игр больше пяти после смены тарифа, новые игры доступны на Pro.") from exc
        except TimeoutError as exc:
            raise HTTPException(408, "Upload timed out") from exc
        except ClientDisconnect as exc:
            raise HTTPException(400, "Upload disconnected") from exc
        finally:
            stage.cleanup()
            if final_path is not None and not committed:
                final_path.unlink(missing_ok=True)


def remove_evicted(user_dir, evicted):
    for row in evicted:
        path = user_dir / row["title_id"] / row["filename"]
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not remove evicted save %s", path)
