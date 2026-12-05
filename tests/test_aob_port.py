import json
import struct
from tempfile import TemporaryFile

import pytest

from server.config import CHUNK_SIZE
from server.services.cheat_port import port_goldhen
from tests.dashboard_helpers import login

PATCH = b"\x55\x48\x89\xe5\x90\x90\x90\xc3"
TITLE = "CUSA00002"


def document(pattern="55 48 89 E5 ? ** 90 C3", *, offset="0"):
    write = {"offset": offset, "on": "90909090", "off": "554889E5"}
    if pattern:
        write["pattern"] = pattern
    return json.dumps({"name": "Fixture", "title_id": "CUSA00001", "version": "01.00", "credits": ["Test"],
                       "mods": [{"name": "Patch", "type": "checkbox", "memory": [write]}]}).encode()


def elf(payload, *, zero_fill=0):
    header = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01".ljust(16, b"\0"),
                         0xFE10, 62, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    first = struct.pack("<IIQQQQQQ", 1, 4, 0, 0x400000, 0, 0x1000, 0x1000, 0x1000)
    second = struct.pack("<IIQQQQQQ", 1, 5, 0x1000, 0x404000, 0, len(payload), len(payload) + zero_fill, 0x1000)
    return (header + first + second).ljust(0x1000, b"\0") + payload


def port(cheat, target, *, raw_base=0, source=None):
    with TemporaryFile() as doc, TemporaryFile() as image, TemporaryFile() as original:
        doc.write(cheat)
        doc.seek(0)
        image.write(target)
        image.seek(0)
        if source:
            original.write(source)
            original.seek(0)
        return port_goldhen(doc, image, TITLE, "01.04", target_base=raw_base,
                            source=original if source else None)


def test_mask_crosses_window_and_raw_addresses():
    prefix = CHUNK_SIZE - 7
    result = port(document(), b"\0" * prefix + PATCH, raw_base=0x800)
    assert result["results"] == [{"name": "Patch", "status": "PORTED"}]
    assert result["file"]["id"] == TITLE and result["file"]["version"] == "01.04"
    assert result["file"]["credits"] == ["Test"]
    assert result["file"]["mods"][0]["memory"][0]["offset"] == f"{0x800 + prefix:X}"


def test_elf_translates_virtual_address_and_can_derive_source_signature():
    result = port(document(None, offset="4003"), elf(b"\0" * 0x20 + PATCH),
                  source=elf(b"\0" * 3 + PATCH))
    assert result["file"]["mods"][0]["memory"][0]["offset"] == "4020"


def test_goldhen_metadata_unequal_patch_lengths_and_fixed_code_cave():
    cheat = json.loads(document(offset="4000"))
    mod = cheat["mods"][0]
    mod.update(description="Trainer note", comment="Verify the jump", category={"name": "Test"})
    mod["memory"][0]["on"] = "9090909090"
    cave = {"offset": "4030", "on": "9090C3", "off": "00"}
    mod["memory"].insert(0, cave)
    result = port(json.dumps(cheat).encode(), elf(b"\0" * 0x20 + PATCH, zero_fill=0x20))
    assert result["results"][0]["status"] == "PORTED"
    assert "0x4030" in result["results"][0]["warning"]
    updated, = result["file"]["mods"]
    for key in ("description", "comment", "category"):
        assert updated[key] == mod[key]
    assert updated["memory"] == [
        cave, {"offset": "4020", "on": "9090909090", "off": "554889E5"},
    ]


def test_code_cave_requires_a_matched_entry_and_entire_write_in_zero_fill():
    cheat = json.loads(document())
    mod = cheat["mods"][0]
    cave = {"offset": "4010", "on": "9090C3", "off": "00"}
    mod["memory"].insert(0, cave)
    target = elf(PATCH, zero_fill=10)
    result = port(json.dumps(cheat).encode(), target)
    assert result["file"] is None
    cave["offset"] = "4008"
    mod["memory"].pop()
    result = port(json.dumps(cheat).encode(), target)
    assert result["file"] is None
    assert result["results"][0]["status"] == "NO_AOB_ENTRY"


@pytest.mark.parametrize(("image", "status"), [(b"\0" * 32, "NOT_FOUND"),
                                               (PATCH * 2, "AMBIGUOUS")])
def test_aob_reports_no_or_multiple_matches(image, status):
    result = port(document(), image)
    assert result["file"] is None and result["results"][0]["status"] == status


def test_aob_dashboard_chunk_uploads_and_scoped_job(client):
    login(client, 7)
    assert client.get("/dashboard/api/aob/page").status_code == 200
    job = client.post("/dashboard/api/aob/uploads").json()["upload"]
    root = f"/dashboard/api/aob/uploads/{job}"
    payload = b"\0" * 20 + PATCH
    for name, contents in (("json", document()), ("target", payload[:22])):
        assert client.post(f"{root}/parts/{name}?offset=0", content=contents).status_code == 200
    login(client, 8)
    assert client.post(f"{root}/parts/target?offset=22", content=payload[22:]).status_code == 404
    login(client, 7)
    assert client.post(f"{root}/parts/target?offset=22", content=payload[22:]).status_code == 200
    query = {"title": TITLE, "version": "01.04"}
    assert client.post(root + "/port", params=query).json()["file"]["id"] == TITLE
    assert client.post(root + "/port", params=query).status_code == 404
