"""Transform a cleartext save ZIP or a SAV1 stream decrypted on the client."""

import io
import struct
import zipfile
import zlib
from contextlib import ExitStack, contextmanager

from server.config import CHUNK_SIZE, MAX_UPLOAD_SIZE
from server.formats.archive_safety import (
    MAX_EXPANDED,
    MAX_MEMBER,
    MAX_SAVE_ENTRIES,
    SaveFormatError,
    check_path,
    copy_zip_member,
    path_key,
    validate_zip_stream,
)
from server.security import PS4_MAGIC, ZIP_MAGIC


class SaveArchive:
    def __init__(self, source, size, *, cloud=False):
        self.source = source
        self.zip = None
        self.entries = {}
        self.paths = {}
        self.cloud = cloud
        self.entry_limit = 4096 if cloud else MAX_SAVE_ENTRIES
        self.expanded = 0
        self.size = size

    def add(self, name, size, member, directory=False):
        check_path(name, directory)
        key = name.rstrip("/")
        self.expanded += size
        normalized = path_key(key)
        if (len(self.entries) >= self.entry_limit or size > MAX_MEMBER or self.expanded > MAX_EXPANDED
                or normalized in self.paths):
            raise SaveFormatError("Duplicate or oversized archive")
        self.paths[normalized] = directory
        self.entries[key] = (name, size, member, directory)

    def index(self, stack):
        source = self.source
        magic = source.read(6)
        source.seek(0)
        if self.cloud and not magic.startswith(b"SAV1"):
            raise SaveFormatError("Expected decrypted SAV1")
        if magic.startswith(ZIP_MAGIC):
            validate_zip_stream(source, self.size)
            self.zip = stack.enter_context(zipfile.ZipFile(source))
            for item in self.zip.infolist():
                self.add(item.filename, item.file_size, item, item.is_dir())
        else:
            if magic == PS4_MAGIC:
                source.seek(54)
            if source.read(4) != b"SAV1":
                raise SaveFormatError("Expected a ZIP or client-decrypted SAV1")
            while True:
                path_size, = struct.unpack("<H", source.read(2))
                if not path_size and source.tell() == self.size:
                    break
                if not 1 <= path_size <= 511:
                    raise SaveFormatError("Invalid SAV1 record")
                size, = struct.unpack("<I", source.read(4))
                name = source.read(path_size).decode("utf-8")
                offset = source.tell()
                if offset + size > self.size:
                    raise SaveFormatError("Truncated SAV1 record")
                self.add(name, size, offset)
                source.seek(size, io.SEEK_CUR)

        for key in self.paths:
            parent = key
            while "/" in parent:
                parent = parent.rsplit("/", 1)[0]
                if parent in self.paths and not self.paths[parent]:
                    raise SaveFormatError("Archive path conflicts with a file")

    def copy(self, entry, output):
        _, size, member, directory = entry
        if directory:
            return
        if self.zip is not None:
            copy_zip_member(self.source, member, output)
        else:
            self.source.seek(member)
            while size:
                chunk = self.source.read(min(size, CHUNK_SIZE))
                if not chunk:
                    raise SaveFormatError("Truncated SAV1 payload")
                output.write(chunk)
                size -= len(chunk)

    def metadata(self, require_keystone=True, *, allow_root=False):
        matches = [
            key for key, entry in self.entries.items()
            if not entry[3] and (
                key == "sce_sys/param.sfo" or key.endswith("/sce_sys/param.sfo")
                or (allow_root and key == "param.sfo")
            )
        ]
        if len(matches) != 1:
            raise SaveFormatError("Expected exactly one param.sfo")
        sfo_key = matches[0]
        keystone_key = sfo_key.removesuffix("param.sfo") + "keystone"
        keystone = self.entries.get(keystone_key)
        if (require_keystone and not keystone) or (keystone and (keystone[3] or not 1 <= keystone[1] <= CHUNK_SIZE)):
            raise SaveFormatError("Missing or invalid keystone")
        if self.entries[sfo_key][1] > CHUNK_SIZE:
            raise SaveFormatError("SFO is too large")
        with io.BytesIO() as buffer:
            self.copy(self.entries[sfo_key], buffer)
            return sfo_key, keystone_key, buffer.getvalue()


@contextmanager
def open_save(source, *, cloud=False):
    size = source.seek(0, io.SEEK_END)
    if not 0 < size <= MAX_UPLOAD_SIZE:
        raise SaveFormatError("Invalid archive size")
    source.seek(0)
    try:
        with ExitStack() as stack:
            archive = SaveArchive(source, size, cloud=cloud)
            archive.index(stack)
            yield archive
    except (zipfile.BadZipFile, EOFError, UnicodeError, struct.error, zlib.error,
            NotImplementedError, RuntimeError) as exc:
        raise SaveFormatError("Invalid save archive") from exc
