"""Import a catalog from a local file or HTTPS URL.

JSON is an array of records (or {"titles": [...]}). TSV uses column headers.
Fields: title_id, group_id, region, game_name. Sony catalog aliases
concept_id/concept_name_en and the territory prefix of content_id are supported.
Keep separate editions in separate groups when their saves differ.
"""

import argparse
import asyncio
import csv
import io
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from .config import Settings
from .database import Database
from .security import TITLE_PATTERN

MAX_CATALOG = 8 * 1024**2
REGIONS = {"US", "EU", "JP", "ASIA"}
TERRITORIES = {"UP": "US", "EP": "EU", "JP": "JP", "HP": "ASIA"}
FALLBACK = (
    ("CUSA00527", "witcher-3-standard", "US", "The Witcher 3: Wild Hunt"),
    ("CUSA01439", "witcher-3-standard", "EU", "The Witcher 3: Wild Hunt"),
    ("CUSA05574", "witcher-3-goty", "EU", "Ведьмак 3: Дикая Охота"),
    ("CUSA00207", "bloodborne-standard", "EU", "Bloodborne"),
    ("CUSA00900", "bloodborne-standard", "US", "Bloodborne"),
    ("CUSA00299", "bloodborne-standard", "JP", "Bloodborne"),
    ("CUSA03041", "rdr2-standard", "US", "Red Dead Redemption 2"),
    ("CUSA08519", "rdr2-standard", "EU", "Red Dead Redemption 2"),
    ("CUSA07408", "gow-2018-standard", "US", "God of War"),
    ("CUSA07410", "gow-2018-standard", "EU", "God of War"),
)


def read_catalog(source: str):
    url = urlsplit(source)
    if url.scheme:
        if url.scheme != "https":
            raise ValueError("Catalog URLs must use HTTPS")
        with urlopen(source, timeout=10) as response:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Catalog redirect must use HTTPS")
            raw = response.read(MAX_CATALOG + 1)
    else:
        with Path(source).open("rb") as stream:
            raw = stream.read(MAX_CATALOG + 1)
    if len(raw) > MAX_CATALOG:
        raise ValueError("Catalog is too large")
    content = raw.decode("utf-8-sig")
    if content.lstrip().startswith(("[", "{")):
        records = json.loads(content)
        if isinstance(records, dict):
            records = records.get("titles")
        if not isinstance(records, list):
            raise ValueError("Expected a JSON title list")
    else:
        records = csv.DictReader(io.StringIO(content), delimiter="\t")

    rows = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Expected a title record")
        title_id = str(record.get("title_id") or "").strip().upper()
        group_id = str(record.get("group_id") or record.get("concept_id") or "").strip()
        game_name = str(record.get("game_name") or record.get("concept_name_en") or "").strip()
        prefix = str(record.get("content_id") or "")[:2].upper()
        region = str(record.get("region") or TERRITORIES.get(prefix, "")).strip().upper()
        if not TITLE_PATTERN.fullmatch(title_id) or region not in REGIONS:
            raise ValueError(f"Invalid title or territory: {title_id}")
        if not 1 <= len(group_id) <= 128 or not 1 <= len(game_name) <= 200:
            raise ValueError(f"Missing or invalid game metadata: {title_id}")
        row = title_id, group_id, region, game_name
        if rows.setdefault(title_id, row) != row:
            raise ValueError(f"Conflicting title: {title_id}")
    if not rows:
        raise ValueError("Catalog is empty")
    return list(rows.values())


async def refresh_regions(db: Database, source: str | None = None) -> int:
    await db.update_title_regions(FALLBACK, overwrite=False)
    if not source:
        return 0
    try:
        rows = await asyncio.to_thread(read_catalog, source)
    except OSError as exc:
        logging.getLogger(__name__).warning("Region catalog unavailable: %s", exc)
        return 0
    await db.update_title_regions(rows)
    return len(rows)


async def run(source):
    db = await Database.open(Settings.load().db_path)
    try:
        print(f"Imported {await refresh_regions(db, source)} external title records.")
    finally:
        await db.connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="Local JSON/TSV file or HTTPS URL")
    asyncio.run(run(parser.parse_args().source))
