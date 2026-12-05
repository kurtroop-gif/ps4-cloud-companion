import json
import re

VERSION = re.compile(r"[0-9]{2}\.[0-9]{2}")


def describe_cheat(row, target, version):
    payload = json.loads(row["payload_json"])
    exact = row["title_id"] == target and (version is None or row["version"] == version)
    ready = (payload["type"] == "checkbox"
             and all("signature" in write for write in payload["memory"]))
    return {**{key: row[key] for key in (
        "id", "title_id", "game_name", "version", "cheat_name", "format", "updated_at", "region"
    )}, "status": "ready" if exact else "aob_candidate", "portable": ready, "payload": payload}


async def search(db, title, version=None, limit=20):
    rows = await db.search_cheats(title, version, limit)
    return [describe_cheat(row, title, version) for row in rows]
