from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from server.api.file_response import TemporaryZipResponse
from server.api.key_input import read_key_input
from server.services.file_limits import limit_http_files
from server.services.save_export import export_save


async def clean_zip_response(request, owner, save_id, *, use_stored=False):
    if request.url.scheme != "https":
        raise HTTPException(403, "Для экспорта требуется HTTPS.")
    limit_http_files(request, owner)
    raw_key = bytearray()
    directory = TemporaryDirectory(prefix="companion-clean-zip-")
    ready = False
    try:
        await read_key_input(request, raw_key)
        path = Path(directory.name) / "save.zip"
        filename = await export_save(request.app.state, owner, save_id, raw_key, path, use_stored=use_stored)
        response = TemporaryZipResponse(path, directory, "", filename=filename)
        ready = True
        return response
    finally:
        raw_key[:] = bytes(len(raw_key))
        if not ready:
            directory.cleanup()
