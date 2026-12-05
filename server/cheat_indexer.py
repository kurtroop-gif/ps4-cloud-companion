"""Import checked-out GoldHEN files with python -m server.cheat_indexer DIRECTORY.

Optional per-write sample is instruction-aligned hex with a byte patch_offset
relative to its start. Standard files without a sample use off bytes as context.
"""

import argparse
import asyncio
import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import Settings
from .database import Database
from .security import TITLE_PATTERN
from .services.aob import build_signature
from .services.catalog import VERSION

MAX_FILE = 1024 * 1024
LOG = logging.getLogger(__name__)
FALLBACK = (
    ("CUSA00527", "The Witcher 3: Wild Hunt"),
    ("CUSA00900", "Bloodborne"),
)


def text(value, limit=200):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or "\0" in value:
        raise ValueError("Invalid cheat text")
    return value.strip()


def hex_bytes(value, limit):
    cleaned = re.sub(r"[\s-]", "", text(value, limit * 3))
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", cleaned) or len(cleaned) > limit * 2:
        raise ValueError("Invalid patch bytes")
    return bytes.fromhex(cleaned)


def normalize_write(item):
    offset = item["offset"]
    if isinstance(offset, str):
        offset = int(offset, 16)
    if type(offset) is not int or not 0 <= offset <= 2**53 - 1:
        raise ValueError("Invalid patch offset")
    on = hex_bytes(item["on"], 4096)
    off = hex_bytes(item["off"], 4096) if item.get("off") else b""
    section = item.get("section", 0)
    section = int(section) if section is not None else 0
    if not 0 <= section <= 255:
        raise ValueError("Invalid section")
    write = {"offset": f"{offset:X}", "on": on.hex().upper(), "off": off.hex().upper(),
             "section": section}
    supported = {"offset", "on", "off", "section", "sample", "patch_offset", "unsupported"}
    if section == 0 and not item.get("unsupported") and not (item.keys() - supported):
        try:
            sample = hex_bytes(item["sample"], 256) if "sample" in item else None
            patch_offset = item.get("patch_offset", 0)
            if type(patch_offset) is not int:
                raise ValueError("Invalid sample patch offset")
            write["signature"] = build_signature(on, off, sample, patch_offset)
        except ValueError:
            pass
    return write


def parse_json(data):
    doc = json.loads(data)
    return doc["id"], doc["name"], doc["version"], doc["process"], doc["mods"], doc.get("credits", [])


def parse_shn(data):
    # GoldHEN SHN files can have byte padding after the closing XML tag.
    data = data.rstrip(b"\x00")
    padding = data[-1] if data else 0
    if 1 <= padding <= 16 and data.endswith(bytes([padding]) * padding):
        data = data[:-padding]
    if b"\0" in data or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", data, re.I):
        raise ValueError("DTD is unsupported")
    doc = ET.fromstring(data)
    if doc.tag != "Trainer":
        raise ValueError("Invalid SHN trainer")
    mods = []
    for cheat in doc.findall("Cheat"):
        mods.append({"name": cheat.attrib["Text"], "type": "checkbox", "memory": [
            {"offset": line.findtext("Offset"), "on": line.findtext("ValueOn"),
             "off": line.findtext("ValueOff"), "section": line.findtext("Section"),
             "unsupported": any(field.tag not in {"Offset", "ValueOn", "ValueOff", "Section"}
                                for field in line)}
            for line in cheat.findall("Cheatline")
        ]})
    return (doc.attrib["Cusa"], doc.attrib["Game"], doc.attrib["Version"],
            doc.attrib["Process"], mods, [doc.attrib["Moder"]] if doc.attrib.get("Moder") else [])


def rows_for(data, format, *, fixture=False, strict=True):
    title, game, version, process, mods, credits = data
    if isinstance(version, str) and re.fullmatch(r"[0-9]\.[0-9]{2}", version):
        version = "0" + version
    if not TITLE_PATTERN.fullmatch(title) or not VERSION.fullmatch(version):
        raise ValueError("Invalid TitleID or version")
    if not isinstance(mods, list) or not isinstance(credits, list):
        raise ValueError("Invalid mods or credits")
    game, process = text(game), text(process, 64)
    credits = [credit for credit in credits[:16] if isinstance(credit, str) and len(credit) <= 200]
    for mod in mods:
        try:
            name = text(mod["name"])
            kind = text(mod.get("type", "checkbox"), 24)
            memory = mod["memory"]
            if not isinstance(memory, list) or not 1 <= len(memory) <= 64:
                raise ValueError("Invalid memory writes")
            writes = [normalize_write(write) for write in memory]
            payload = {"type": kind, "process": process, "memory": writes,
                       "credits": credits, "fixture": fixture}
            if kind != "checkbox":
                for write in writes:
                    write.pop("signature", None)
            encoded = json.dumps(payload, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > 64 * 1024:
                raise ValueError("Mod exceeds serialized size limit")
            yield title, game, version, name, format, encoded
        except (KeyError, TypeError, ValueError):
            if strict:
                raise
            LOG.warning("Skipped an invalid mod for %s %s", title, version)


def seed_rows():
    for title, game in FALLBACK:
        mods = [{"name": "Синтетический AOB-образец", "memory": [
            {"offset": "20", "on": "909090", "off": "4889E5",
             "sample": "554889E5E811223344488D0533221100C3", "patch_offset": 1}
        ]}]
        yield from rows_for((title, game, "01.00", "fixture.bin", mods, []), "json", fixture=True)


def read_files(directory):
    root = Path(directory)
    if not root.is_dir():
        raise ValueError("Expected an existing cheat directory")
    for path in sorted(root.rglob("*")):
        suffix = path.suffix.lower()
        if suffix not in {".json", ".shn", ".mods"} or path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise ValueError("Cheat file exceeds size limit")
            yield list(rows_for(parse_shn(data) if suffix == ".shn" else parse_json(data),
                                "shn" if suffix == ".shn" else "json", strict=False))
        except (KeyError, TypeError, ValueError, ET.ParseError, OSError) as exc:
            LOG.warning("Skipping %s: %s", path.name, exc)


async def import_directory(db, directory):
    # Step the synchronous parser on a worker; only one file's rows live in memory.
    batches = iter(read_files(directory))
    count = 0
    while (rows := await asyncio.to_thread(next, batches, None)) is not None:
        await db.upsert_cheats(rows)
        count += len(rows)
    return count


async def run(directory):
    db = await Database.open(Settings.load().db_path)
    try:
        await db.upsert_cheats(seed_rows(), overwrite=False)
        print(f"Imported {await import_directory(db, directory)} cheat records.")
    finally:
        await db.connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    asyncio.run(run(parser.parse_args().directory))
