"""Exercise the Linux client against real Uvicorn on a temporary loopback socket."""

import asyncio
import hashlib
import json
import os
import selectors
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import uvicorn

from server.database import Database
from server.main import app


async def confirm_code(db_path: Path, code: str) -> None:
    db = await Database.open(db_path)
    try:
        assert await db.link_device(code, 123456789)
    finally:
        await db.connection.close()


def get(url: str, token: str):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    return urllib.request.urlopen(req, timeout=5)


def run_client(binary: str, base: str, directory: Path, db_path: Path) -> int:
    saves_root = directory / "mock-saves"
    save = saves_root / "CUSA00234"
    (save / "nested").mkdir(parents=True)
    fields = {
        "TITLE": "Mock & café",
        "TITLE_ID": "CUSA00234",
        "MAINTITLE": "Игра & \"тест\"",
        "SUBTITLE": "Название главы",
        "SAVEDATA_DIRECTORY": "slot01",
    }
    keys, values, entries = bytearray(), bytearray(), bytearray()
    for key, value in fields.items():
        encoded = value.encode() + b"\0"
        entries += struct.pack("<HHIII", len(keys), 0x204, len(encoded), len(encoded), len(values))
        keys += key.encode() + b"\0"
        values += encoded
    key_offset = 20 + len(entries)
    sfo = (struct.pack("<4s4I", b"\0PSF", 0x101, key_offset, key_offset + len(keys), len(fields))
           + entries + keys + values)
    (save / "param.sfo").write_bytes(sfo)
    progress = bytes(range(251)) * 300
    (save / "nested" / "progress.dat").write_bytes(progress)
    (saves_root / "ignore.txt").touch()
    config = directory / "config.ini"
    config.write_text(f"# LAN config\nserver_url={base}\npoll_interval=5\n")
    with subprocess.Popen(
        [binary, base, str(config), str(saves_root)], stdout=subprocess.PIPE, text=True
    ) as client:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(client.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=15):
                    raise RuntimeError("Client did not emit a pairing code")
            code = client.stdout.readline().strip()
            assert len(code) == 6 and code.isascii() and code.isdigit(), repr(code)
            asyncio.run(confirm_code(db_path, code))
            output, _ = client.communicate(timeout=15)
            assert client.returncode == 0, f"Client exited with {client.returncode}"
        finally:
            if client.poll() is None:
                client.kill()
                client.wait(timeout=5)

    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    token = next(line.removeprefix("api_token=") for line in config.read_text().splitlines()
                 if line.startswith("api_token="))
    with get(f"{base}/saves/list", token) as response:
        [saved] = json.load(response)
    assert saved["id"] == int(output.strip())
    assert saved["title_id"] == "CUSA00234"
    assert saved["game_name"] == fields["TITLE"]
    assert saved["game_title"] == fields["MAINTITLE"]
    assert saved["save_subtitle"] == fields["SUBTITLE"]
    assert saved["dir_name"] == fields["SAVEDATA_DIRECTORY"]
    assert saved["size"] == (
        54 + 4 + 6 + len("param.sfo") + len(sfo) + 6 + len("nested/progress.dat") + len(progress) + 2
    )
    with get(f"{base}/saves/download/{saved['id']}", token) as response:
        header = response.read(54)
        assert header[:6] == b"PS4CS\x01"
        assert hashlib.file_digest(response, "sha256").digest() == header[22:]
    check_cloud_restore(binary, base, directory, config, token, saved["id"], progress)
    check_cross_title_queue(binary, directory, config, db_path, token, saved["id"], progress)
    return saved["size"]


def check_cross_title_queue(binary, directory, config, db_path, token, save_id, progress):
    async def enqueue():
        db = await Database.open(db_path)
        try:
            device = await db.one("SELECT device_id FROM devices WHERE api_token=?", (token,))
            return await db.add_restore_job(device["device_id"], 7, "CUSA00234", "slot01", save_id, None)
        finally:
            await db.connection.close()

    job = asyncio.run(enqueue())
    live, backup, stage = (directory / name for name in ("queue-live", "queue-backup", "queue-stage"))
    for path in (live, backup, stage):
        path.mkdir()
    (live / "progress.dat").write_bytes(b"cross-title snapshot")
    subprocess.run([binary, "--queue-fixture", str(config), "CUSA11995", str(live), str(backup), str(stage)],
                   check=True, timeout=15)
    assert (live / "nested/progress.dat").read_bytes() == progress
    assert (backup / "CUSA00234/latest/progress.dat").read_bytes() == b"cross-title snapshot"
    async def verify():
        db = await Database.open(db_path)
        try:
            row = await db.one("SELECT status FROM restore_jobs WHERE id=?", (job,))
            assert row["status"] == "done"
        finally:
            await db.connection.close()

    asyncio.run(verify())
    print("Cross-title queue passed: target-scoped snapshot and ACK")


async def test_proxy_app(scope, receive, send):
    if scope["type"] == "http" and scope["path"].startswith("/sync/restore/"):
        # Model TLS termination in the test proxy while keeping the loopback fixture simple.
        scope = {**scope, "scheme": "https"}
    await app(scope, receive, send)


def check_cloud_restore(binary, base, directory, config, token, save_id, progress):
    live = directory / "cloud-live"
    backup = directory / "cloud-backup"
    stage = directory / "cloud-stage"
    for path in (live, backup, stage):
        path.mkdir()
    (live / "progress.dat").write_bytes(b"old local progress")
    args = [binary, "--cloud-fixture", str(config), str(save_id), str(live), str(backup), str(stage)]
    subprocess.run(args, check=True)
    snapshot = backup / "CUSA00234" / "latest"
    assert (snapshot / "progress.dat").read_bytes() == b"old local progress"
    assert (live / "nested" / "progress.dat").read_bytes() == progress
    assert not list(stage.iterdir())

    with get(f"{base}/saves/download/{save_id}", token) as response:
        original = response.read()
    corrupt = bytearray(original)
    corrupt[-1] ^= 1

    for title_id, payload in (("CUSA00234", bytes(corrupt)), ("CUSA00001", original)):
        query = urllib.parse.urlencode({"title_id": title_id, "game_name": "Adverse fixture"})
        request = urllib.request.Request(
            f"{base}/saves/upload?{query}", payload,
            {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            bad = json.load(response)["id"]
        args[3] = str(bad)
        assert subprocess.run(args).returncode == 1
        assert (live / "nested" / "progress.dat").read_bytes() == progress
        assert (snapshot / "progress.dat").read_bytes() == b"old local progress"
        assert not (snapshot.parent / "previous").exists()
        assert not list(stage.iterdir())
    print("Cloud restore passed: binary download, SHA-256, unpack, snapshot, corrupt/wrong-title rejection")


def check_porter(binary: str, base: str, directory: Path) -> None:
    output = directory / "CUSA00207_01.04.json"
    subprocess.run([binary, "--port-fixture", base, str(output)], check=True, timeout=15)
    document = json.loads(output.read_text())
    assert document["id"] == "CUSA00207" and document["version"] == "01.04"
    assert document["process"] == "fixture.bin"
    [mod] = document["mods"]
    assert mod["type"] == "checkbox"
    assert mod["memory"] == [{"offset": "10A0", "on": "909090", "off": "4889E5"}]


def check_safety_net(binary: str, directory: Path) -> None:
    live = directory / "live"
    incoming = directory / "incoming"
    backup = directory / "backup"
    for path in (live, incoming):
        (path / "sce_sys").mkdir(parents=True)
    backup.mkdir()
    (live / "sce_sys" / "identity").write_bytes(b"live metadata")
    (incoming / "sce_sys" / "identity").write_bytes(b"foreign metadata")
    (live / "obsolete").write_bytes(b"old only")
    (live / "progress").write_bytes(b"initial" * 10000)
    args = [binary, "--restore-fixture", str(live), str(incoming), str(backup), "CUSA00207"]
    snapshots = backup / "CUSA00207"

    for current, old in ((b"one", b"initial" * 10000), (b"two", b"one"), (b"three", b"two")):
        (incoming / "progress").write_bytes(current)
        subprocess.run(args, check=True)
        assert (snapshots / "latest" / "progress").read_bytes() == old
        assert (live / "progress").read_bytes() == current
        assert (live / "sce_sys" / "identity").read_bytes() == b"live metadata"
        assert not (live / "obsolete").exists()
        if current == b"one":
            assert (snapshots / "latest" / "obsolete").read_bytes() == b"old only"
    assert {path.name for path in snapshots.iterdir()} == {"latest", "previous"}
    assert (snapshots / "previous" / "progress").read_bytes() == b"one"
    for invalid_root in (incoming, live):
        link = invalid_root / "unsafe"
        link.symlink_to(live / "progress")
        assert subprocess.run(args).returncode == 1
        assert (live / "progress").read_bytes() == b"three"
        assert (snapshots / "latest" / "progress").read_bytes() == b"two"
        link.unlink()
    print("Safety Net passed: snapshot before restore, two-version rotation, metadata protection")


def main(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="ps4-companion-test-") as temp:
        directory = Path(temp)
        check_safety_net(binary, directory)
        db_path = directory / "companions.db"
        os.environ.update(BOT_TOKEN="", DB_PATH=str(db_path), STORAGE_PATH=str(directory / "storage"))
        config = uvicorn.Config(test_proxy_app, log_level="error", access_log=False, timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            worker.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started and worker.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.025)
                if not server.started:
                    raise RuntimeError("Uvicorn did not start")
                size = run_client(binary, base, directory, db_path)
                check_porter(binary, base, directory)
            finally:
                server.should_exit = True
                worker.join(timeout=10)
                if worker.is_alive():
                    raise RuntimeError("Uvicorn did not stop")
        print(f"Linux integration passed: pair, persist token, upload and download {size} bytes, port AOB +128.")


if __name__ == "__main__":
    main(sys.argv[1])
