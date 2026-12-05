"""Shared validation for save package paths, ZIP entries and downloads."""

import re
import stat
import struct
import unicodedata
import zipfile
from pathlib import Path

from server.config import CHUNK_SIZE

MAX_SAVE_ENTRIES = 64
MAX_EXPANDED = 128 * 1024**2
MAX_MEMBER = 64 * 1024**2
MAX_COMPRESSION_RATIO = 25

BLOCKED_SUFFIXES = frozenset("""
.exe .bat .cmd .com .scr .ps1 .sh .elf .sprx .prx .dll .so .dylib .py .js .mjs
.html .htm .svg .xml .php .apk .dmg .iso .jar .zip .rar .7z .tar .gz
""".split())

DOWNLOAD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
}


class SaveFormatError(ValueError):
    pass


def safe_attachment(name):
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", name).lstrip(".")[:160]
    return cleaned or "save"


def check_path(name, directory=False, *, container=False):
    # Check both the original and the compatibility-normalized path because
    # an importer may apply filesystem-specific normalization.
    if not isinstance(name, str) or not 1 <= len(name) <= 1024:
        raise SaveFormatError("Invalid archive path length")
    for path in (name, unicodedata.normalize("NFKC", name)):
        if (any(ch in "\\:<>\"|?*" or unicodedata.category(ch).startswith("C") for ch in path)
                or (directory and not path.endswith("/"))):
            raise SaveFormatError("Unsafe archive path")
        parts = (path[:-1] if directory else path).split("/")
        for part in parts:
            if not part or part in {".", ".."} or part.endswith((" ", ".")):
                raise SaveFormatError("Unsafe archive path")
        if not directory and not container:
            suffix = "." + parts[-1].rsplit(".", 1)[-1].casefold() if "." in parts[-1] else ""
            if suffix in BLOCKED_SUFFIXES:
                raise SaveFormatError("Unsupported file extension")


def path_key(name):
    return unicodedata.normalize("NFKC", name.rstrip("/")).casefold()


def validate_entry(entry):
    directory = entry.is_dir()
    check_path(entry.orig_filename, directory)
    mode = stat.S_IFMT(entry.external_attr >> 16)
    allowed_mode = stat.S_IFDIR if directory else stat.S_IFREG
    if (mode not in (0, allowed_mode) or entry.flag_bits & (1 | 0x40)
            or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            or not 0 <= entry.file_size <= MAX_MEMBER or not 0 <= entry.compress_size <= MAX_MEMBER
            or (directory and entry.file_size)
            or entry.file_size > MAX_COMPRESSION_RATIO * entry.compress_size
            or (entry.compress_type == zipfile.ZIP_STORED and entry.file_size != entry.compress_size)):
        raise SaveFormatError("Unsafe ZIP entry or compression ratio")


def copy_zip_member(source, entry, output):
    """Verify actual expansion and checksum without trusting ZipExtFile's size clamp."""
    import struct
    import zlib


    source.seek(entry.header_offset)
    header = source.read(30)
    if len(header) != 30 or header[:4] != b"PK\x03\x04":
        raise SaveFormatError("Invalid local ZIP header")
    name_size, extra_size = struct.unpack_from("<2H", header, 26)
    source.seek(name_size + extra_size, 1)
    compressed = entry.compress_size
    remaining = entry.file_size
    crc = 0
    decoder = zlib.decompressobj(-15) if entry.compress_type == zipfile.ZIP_DEFLATED else None

    def emit(data):
        nonlocal remaining, crc
        if len(data) > remaining:
            raise SaveFormatError("ZIP member exceeds declared size")
        remaining -= len(data)
        crc = zlib.crc32(data, crc)
        output.write(data)

    while compressed:
        data = source.read(min(compressed, CHUNK_SIZE))
        if not data:
            raise SaveFormatError("Truncated ZIP payload")
        compressed -= len(data)
        if decoder is None:
            emit(data)
            continue
        while data:
            emit(decoder.decompress(data, min(CHUNK_SIZE, remaining + 1)))
            if decoder.unused_data:
                raise SaveFormatError("Unexpected data after compressed ZIP member")
            data = decoder.unconsumed_tail
    if (decoder is not None and not decoder.eof) or remaining or crc != entry.CRC:
        raise SaveFormatError("Incomplete ZIP member or invalid checksum")


def validate_zip(path: Path, size: int):
    with path.open("rb") as source:
        validate_zip_stream(source, size)


def validate_zip_stream(source, size: int, *, max_entries=MAX_SAVE_ENTRIES, save_package=True):
    # Bound the metadata zipfile can load before handing it the archive.
    tail_size = min(size, 65535 + 22 + 20)
    source.seek(size - tail_size)
    tail = source.read(tail_size)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) - end < 22:
        raise zipfile.BadZipFile("Missing central directory")
    _, disk, central_disk, local_count, count, directory_size, offset, comment_size = (
        struct.unpack_from("<4s4H2IH", tail, end)
    )
    if (
        disk or central_disk or local_count != count
        or not 1 <= count <= max_entries
        or directory_size > (MAX_SAVE_ENTRIES * 2048 if save_package else 2 * 1024**2)
        or offset + directory_size != size - tail_size + end
        or end + 22 + comment_size != len(tail)
        or (end >= 20 and tail[end - 20:end - 16] == b"PK\x06\x07")
    ):
        raise zipfile.BadZipFile("Invalid or oversized ZIP directory")
    source.seek(0)
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) != count:
            raise zipfile.BadZipFile("Invalid ZIP entry count")
        total = 0
        paths = {}
        positions = set()
        for entry in entries:
            try:
                if save_package:
                    validate_entry(entry)
                else:
                    check_path(entry.orig_filename, entry.is_dir(), container=True)
                    if stat.S_ISLNK(entry.external_attr >> 16):
                        raise SaveFormatError("Unexpected catalog symlink")
            except SaveFormatError as exc:
                raise zipfile.BadZipFile(str(exc)) from exc
            if save_package:
                with archive.open(entry):
                    # Validate local metadata, filename and nonoverlapping compressed spans.
                    pass
            name = path_key(entry.orig_filename)
            total += entry.file_size
            if ((save_package and total > MAX_EXPANDED) or name in paths or entry.header_offset in positions
                    or not 0 <= entry.header_offset < offset
                    or entry.header_offset + 30 + entry.compress_size > offset):
                raise zipfile.BadZipFile("Invalid, duplicate or oversized ZIP entry")
            paths[name] = entry.is_dir()
            positions.add(entry.header_offset)
        for path in paths:
            while "/" in path:
                path = path.rsplit("/", 1)[0]
                if paths.get(path) is False:
                    raise zipfile.BadZipFile("ZIP path conflicts with a file")
