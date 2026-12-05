import io
import zipfile

import pytest

from server.main import app
from tests.dashboard_helpers import link_console, login, upload_game
from tests.fixtures.saves import SOURCE, make_zip


@pytest.mark.parametrize("name", ["../../evil.txt", "/absolute", "\\outside", "file\tname",
                                 "payload.EXE", "index.html", "child.zip"])
def test_rejects_unsafe_zip_for_device_and_dashboard(client, name):
    headers = link_console(client, 44)
    payload = make_zip({name: b"test"})
    response = client.post("/saves/upload", params={"title_id": SOURCE, "game_name": "Fixture"},
                           content=payload, headers=headers)
    assert response.status_code == 400
    login(client, 44)
    assert client.post("/dashboard/api/imports", content=payload).status_code == 400
    assert not list(app.state.storage.rglob("*.zip"))
    assert not list(app.state.storage.rglob(".upload-*"))



@pytest.mark.parametrize("kind", ["ratio", "symlink", "fifo", "entries", "expanded"])
def test_rejects_package_limits(client, monkeypatch, kind):
    import stat

    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        if kind == "ratio":
            archive.writestr("data.bin", b"x" * 20000, compress_type=zipfile.ZIP_DEFLATED)
        elif kind in {"symlink", "fifo"}:
            link = zipfile.ZipInfo("unsafe")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK if kind == "symlink" else stat.S_IFIFO) << 16
            archive.writestr(link, b"target")
        elif kind == "entries":
            for index in range(65):
                archive.writestr(f"{index}.bin", b"x")
        else:
            monkeypatch.setattr("server.formats.archive_safety.MAX_EXPANDED", 128)
            archive.writestr("a.bin", bytes(65))
            archive.writestr("b.bin", bytes(65))
    headers = link_console(client, 44)
    response = client.post("/saves/upload", params={"title_id": SOURCE, "game_name": "Fixture"},
                           content=stream.getvalue(), headers=headers)
    assert response.status_code == 400



def test_malformed_sfo_and_loose_file_validation(client):
    import struct

    from tests.fixtures.saves import make_sfo

    login(client, 42)
    bad = bytearray(make_sfo(SOURCE))
    struct.pack_into("<I", bad, 16, 257)
    for param in (b"\x00PSF", bytes(bad), make_sfo(SOURCE)[:-1]):
        package = make_zip({"sce_sys/param.sfo": param})
        assert client.post("/dashboard/api/resign?action=inspect", content=package).status_code == 400
    assert client.post("/dashboard/api/imports", files=[
        ("files", ("param.sfo", make_sfo(SOURCE))),
        ("files", ("evil.html", b"<script>alert(1)</script>")),
    ]).status_code == 400



def test_upload_rate_counts_ip_and_owner(client):
    first = link_console(client, 41)
    second = link_console(client, 42)
    app.state.file_limits.limit = 10
    for _ in range(10):
        assert upload_game(client, first, SOURCE).status_code == 201
    limited = upload_game(client, second, SOURCE)
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    client._transport.client = ("192.168.1.12", 50000)
    assert upload_game(client, first, SOURCE).status_code == 429
    assert upload_game(client, second, SOURCE).status_code == 201
