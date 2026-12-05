from fastapi.responses import FileResponse

from server.services.downloads import attachment_options


class TemporaryZipResponse(FileResponse):
    def __init__(self, path, directory, title, filename=None):
        super().__init__(path, media_type="application/zip", **attachment_options(filename or f"{title}.zip"))
        self.directory = directory

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.directory.cleanup()
