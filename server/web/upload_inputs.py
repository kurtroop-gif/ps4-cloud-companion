import anyio
from fastapi import HTTPException
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from server.config import CHUNK_SIZE, MAX_UPLOAD_SIZE
from server.formats.archive_safety import MAX_SAVE_ENTRIES, SaveFormatError, check_path
from server.services.adaptation import pack_loose_save


class SaveMultipartParser(MultiPartParser):
    header_size = 0

    def on_header_field(self, data, start, end):
        self.check_header(start, end)
        super().on_header_field(data, start, end)

    def on_header_value(self, data, start, end):
        self.check_header(start, end)
        super().on_header_value(data, start, end)

    def check_header(self, start, end):
        self.header_size += end - start
        if self.header_size > 4096:
            raise MultiPartException("Заголовок multipart слишком большой.")

    def on_part_begin(self):
        super().on_part_begin()
        self.header_size = 0


async def bounded_resign_body(request):
    size = 0
    async for data in request.stream():
        size += len(data)
        if size > MAX_UPLOAD_SIZE:
            raise HTTPException(413, "Лимит загрузки 30 МиБ.")
        for start in range(0, len(data), CHUNK_SIZE):
            yield data[start:start + CHUNK_SIZE]


async def write_resign_input(request, source):
    try:
        with anyio.fail_after(120):
            await receive_resign_input(request, source)
    except TimeoutError as exc:
        raise HTTPException(408, "Время загрузки истекло.") from exc


async def receive_resign_input(request, source):
    if request.headers.get("content-type", "").lower().startswith("multipart/form-data;"):
        try:
            form = await SaveMultipartParser(request.headers, bounded_resign_body(request),
                                             max_files=MAX_SAVE_ENTRIES, max_fields=0).parse()
        except MultipartParseError as exc:
            raise SaveFormatError("Invalid multipart syntax") from exc
        try:
            files = form.getlist("files")
            if not files or len(files) != len(form.multi_items()) or not all(isinstance(f, UploadFile) for f in files):
                raise SaveFormatError("Expected multipart files")
            if len(files) == 1 and (files[0].filename or "").lower().endswith(".zip"):
                check_path(files[0].filename, container=True)
                async with await anyio.open_file(source, "wb") as stream:
                    while data := await files[0].read(CHUNK_SIZE):
                        await stream.write(data)
            else:
                await anyio.to_thread.run_sync(pack_loose_save, source, [(f.filename, f.file) for f in files])
        finally:
            await form.close()
        return
    async with await anyio.open_file(source, "wb") as stream:
        async for data in bounded_resign_body(request):
            await stream.write(data)
