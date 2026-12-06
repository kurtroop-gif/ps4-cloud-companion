"""Read the current client release published by the standalone release script."""

import json
import os
import stat
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlsplit

from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

PRX = "cloud_companion.prx"
PKG = "PS4_Cloud_Companion_Installer.pkg"
DOWNLOAD_PATH = f"/downloads/{PKG}"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
VERSION_PATTERN = r"^[0-9]+\.[0-9]+\.[0-9]+$"


class ReleaseManifest(BaseModel):
    version: str = Field(max_length=31, pattern=VERSION_PATTERN)
    prx_sha256: str = Field(pattern=SHA256_PATTERN)
    prx_size: int = Field(strict=True, gt=0, le=4 * 1024**2)
    pkg_sha256: str = Field(pattern=SHA256_PATTERN)
    released_at: datetime

    def status(self):
        return {"latest_prx_version": self.version, "latest_prx_sha256": self.prx_sha256}


@contextmanager
def release_directory(storage):
    fd = os.open(storage / "releases", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def open_asset(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        os.close(fd)
        raise ValueError("Invalid release file")
    return fd, info


def read_manifest(directory):
    fd, _ = open_asset(directory, "manifest.json")
    with os.fdopen(fd, "rb") as stream:
        document = stream.read(4097)
    if len(document) > 4096:
        raise ValueError("Release manifest exceeds size limit")
    return ReleaseManifest.model_validate(json.loads(document))


def current_release(storage):
    try:
        with release_directory(storage) as directory:
            manifest = read_manifest(directory)
            for asset in (PRX, PKG):
                fd, info = open_asset(directory, asset)
                os.close(fd)
                if asset == PRX and info.st_size != manifest.prx_size:
                    return None
            return manifest
    except (OSError, ValueError):
        return None


class ReleaseFileResponse(FileResponse):
    def __init__(self, fd, info, filename):
        # Pin the inode across an atomic directory exchange and deletion.
        self.fd = fd
        super().__init__(f"/proc/self/fd/{fd}", stat_result=info, filename=filename,
                         media_type="application/octet-stream",
                         headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def __call__(self, scope, receive, send):
        try:
            extensions = dict(scope.get("extensions", {}))
            extensions.pop("http.response.pathsend", None)
            await super().__call__({**scope, "extensions": extensions}, receive, send)
        finally:
            os.close(self.fd)


def release_asset(storage, name, expected_sha256=None):
    try:
        with release_directory(storage) as directory:
            manifest = read_manifest(directory)
            if expected_sha256 is not None and manifest.prx_sha256 != expected_sha256:
                return None
            fd, info = open_asset(directory, name)
            if name == PRX and info.st_size != manifest.prx_size:
                os.close(fd)
                return None
            return ReleaseFileResponse(fd, info, name)
    except (OSError, ValueError):
        return None


def installer_url(state, *, absolute=False):
    if current_release(state.storage):
        return state.settings.dashboard_base_url + DOWNLOAD_PATH if absolute else DOWNLOAD_PATH
    fallback = state.settings.installer_pkg_url
    try:
        parsed = urlsplit(fallback)
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            return fallback
    except ValueError:
        pass
    return None
