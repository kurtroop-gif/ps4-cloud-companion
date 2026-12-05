"""Transform a cleartext save ZIP or a SAV1 stream decrypted on the client."""

import struct

from server.config import CHUNK_SIZE
from server.formats.archive_safety import SaveFormatError
from server.security import TITLE_PATTERN

MAX_SFO_ENTRIES = 256


def sfo_entries(sfo):
    if not 20 <= len(sfo) <= CHUNK_SIZE:
        raise SaveFormatError("Invalid SFO size")
    magic, version, keys, values, count = struct.unpack_from("<4s4I", sfo)
    if (magic != b"\0PSF" or version != 0x101 or not 1 <= count <= MAX_SFO_ENTRIES
            or not 20 + 16 * count <= keys < values <= len(sfo)):
        raise SaveFormatError("Invalid SFO header")
    fields = {}
    spans = []
    for index in range(count):
        key, fmt, length, capacity, start = struct.unpack_from("<HHIII", sfo, 20 + 16 * index)
        if key >= values - keys or length > capacity or capacity > len(sfo) - values - start:
            raise SaveFormatError("Invalid SFO entry")
        end_key = sfo.find(b"\0", keys + key, values)
        if end_key <= keys + key or end_key - keys - key > 64:
            raise SaveFormatError("Invalid SFO key")
        name = sfo[keys + key:end_key]
        if name in fields:
            raise SaveFormatError("Duplicate SFO key")
        offset = values + start
        fields[name] = fmt, offset, length
        if capacity:
            spans.append((offset, offset + capacity))
    spans.sort()
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise SaveFormatError("Overlapping SFO fields")
    return fields


def sfo_text(sfo, entry, limit):
    fmt, offset, length = entry
    raw = sfo[offset:offset + length]
    if fmt != 0x204 or not 1 <= length <= limit + 1 or raw[-1:] != b"\0" or b"\0" in raw[:-1]:
        raise SaveFormatError("Invalid SFO text")
    try:
        return raw[:-1].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SaveFormatError("Invalid SFO encoding") from exc


def title_field(sfo, fields=None):
    fields = sfo_entries(sfo) if fields is None else fields
    entry = fields.get(b"TITLE_ID")
    if entry is None:
        raise SaveFormatError("SFO does not contain TITLE_ID")
    title = sfo_text(sfo, entry, 9)
    if not TITLE_PATTERN.fullmatch(title):
        raise SaveFormatError("Invalid SFO TitleID")
    return title, entry[1]

def resign_sfo(sfo, account_id=None, target=None, *, cloud_title=None):
    fields = sfo_entries(sfo)
    if cloud_title and b"TITLE_ID" not in fields:
        # Native SaveData SFOs can omit TITLE_ID. The PRX uses the mounted game's Title ID.
        title, title_offset = cloud_title, None
    else:
        title, title_offset = title_field(sfo, fields)
    try:
        fmt, offset, length = fields[b"ACCOUNT_ID"]
    except KeyError as exc:
        raise SaveFormatError("Missing ACCOUNT_ID") from exc
    if fmt != 4 or length != 8:
        raise SaveFormatError("Invalid binary ACCOUNT_ID")
    info = {"title_id": title, "account_id": f"{int.from_bytes(sfo[offset:offset+8], 'little'):016x}"}
    for key in ("SAVEDATA_DIRECTORY", "SUBTITLE"):
        entry = fields.get(key.encode("ascii"))
        info[key.lower()] = sfo_text(sfo, entry, 1024) if entry and entry[2] else ""
    if account_id is None:
        return info
    result = bytearray(sfo)
    result[offset:offset+8] = int(account_id, 16).to_bytes(8, "little")
    if target:
        if title_offset is None or not TITLE_PATTERN.fullmatch(target):
            raise SaveFormatError("Invalid target TitleID")
        result[title_offset:title_offset+9] = target.encode("ascii")
    return result
