"""Refresh configured catalog snapshots before publishing either one to SQLite."""

import asyncio
import json
import logging
import re
import time
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from xml.etree.ElementTree import ParseError

from server.cheat_indexer import MAX_FILE, parse_json, parse_shn, rows_for
from server.config import CHUNK_SIZE
from server.formats.archive_safety import validate_zip_stream
from server.region_indexer import MAX_CATALOG, read_catalog

INTERVAL = 24 * 3600
MAX_ARCHIVE = 32 * 1024**2
MAX_EXPANDED = 128 * 1024**2
CHEAT_MEMBER = re.compile(r"CUSA[0-9]{5}_.+\.(json|shn|mods)$", re.I)
logger = logging.getLogger(__name__)


class HTTPSOnlyRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Catalog redirect must use HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, destination, limit):
    if urlsplit(url).scheme != "https":
        raise ValueError("Catalog URL must use HTTPS")
    opener = build_opener(HTTPSOnlyRedirect())
    deadline = time.monotonic() + 120
    with opener.open(url, timeout=15) as response, destination.open("wb") as output:
        length = response.headers.get("Content-Length")
        expected = int(length) if length is not None else None
        if expected is not None and not 0 <= expected <= limit:
            raise ValueError("Catalog exceeds download limit")
        total = 0
        while chunk := response.read(CHUNK_SIZE):
            total += len(chunk)
            if total > limit or time.monotonic() > deadline:
                raise ValueError("Catalog download exceeded its limits")
            output.write(chunk)
        if expected is not None and total != expected:
            raise ValueError("Catalog download is incomplete")


def parse_cheat_file(data, suffix):
    if len(data) > MAX_FILE:
        raise ValueError("Oversized cheat file")
    shn = suffix == ".shn" or (not suffix and data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"))
    return rows_for(parse_shn(data) if shn else parse_json(data),
                    "shn" if shn else "json", strict=False)


def archive_rows(source):
    with source.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            stream.seek(0)
            yield from parse_cheat_file(stream.read(MAX_FILE + 1), "")
            return
        validate_zip_stream(stream, source.stat().st_size, max_entries=12000, save_package=False)
        with zipfile.ZipFile(stream) as archive:
            expanded = 0
            for entry in archive.infolist():
                name = PurePosixPath(entry.filename)
                if not CHEAT_MEMBER.fullmatch(name.name) or entry.is_dir():
                    continue
                expanded += entry.file_size
                if expanded > MAX_EXPANDED or entry.file_size > MAX_FILE:
                    raise ValueError("GoldHEN archive exceeds expanded limits")
                with archive.open(entry) as file:
                    data = file.read(MAX_FILE + 1)
                try:
                    yield from parse_cheat_file(data, name.suffix.lower())
                except (ValueError, KeyError, TypeError, ParseError):
                    logger.warning("Skipping invalid catalog member %s", name.name)


def stage_catalogs(regions_url, cheats_url):
    directory = TemporaryDirectory(prefix="companion-sync-")
    try:
        root = Path(directory.name)
        regions = []
        if regions_url:
            source = root / "regions"
            download(regions_url, source, MAX_CATALOG)
            regions = read_catalog(str(source))
        cheats = root / "cheats"
        count = total = 0
        with cheats.open("wb") as output:
            if cheats_url:
                source = root / "remote"
                download(cheats_url, source, MAX_ARCHIVE)
                for row in archive_rows(source):
                    line = json.dumps(row, ensure_ascii=False).encode() + b"\n"
                    total += len(line)
                    if total > MAX_EXPANDED:
                        raise ValueError("Normalized GoldHEN catalog exceeds size limit")
                    output.write(line)
                    count += 1
                if not count:
                    raise ValueError("GoldHEN catalog contains no valid records")
        return directory, regions, cheats, count
    except BaseException:
        directory.cleanup()
        raise


def staged_rows(path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line)


class SyncWorker:
    def __init__(self, db, regions_url, cheats_url, interval=INTERVAL):
        self.db = db
        self.regions_url = regions_url
        self.cheats_url = cheats_url
        self.interval = interval
        self.requested = asyncio.Event()
        self.running = False

    @property
    def configured(self):
        return bool(self.regions_url or self.cheats_url)

    def trigger(self):
        if not self.configured or self.running or self.requested.is_set():
            return False
        self.requested.set()
        return True

    async def sync_once(self):
        directory, regions, cheats, count = await asyncio.to_thread(
            stage_catalogs, self.regions_url, self.cheats_url
        )
        with directory:
            async with self.db.transaction():
                if regions:
                    await self.db.write_title_regions(regions, True)
                if count:
                    await self.db.write_cheats(staged_rows(cheats), True)
        logger.info("Catalog sync completed (%d regions, %d cheats)", len(regions), count)

    async def run(self):
        while True:
            self.requested.clear()
            self.running = True
            try:
                await self.sync_once()
            except Exception:
                logger.exception("Catalog sync failed; existing catalog was preserved")
            finally:
                self.running = False
            try:
                await asyncio.wait_for(self.requested.wait(), timeout=self.interval)
            except TimeoutError:
                pass
