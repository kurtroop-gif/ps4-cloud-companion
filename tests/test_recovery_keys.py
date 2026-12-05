from dataclasses import replace

from server.main import app
from tests.dashboard_helpers import link_console, login
from tests.test_recovery import KEY, NEW_ACCOUNT, OLD_ACCOUNT, register, unpack_encrypted, upload

UPLOAD = "/devices/recovery-key"
OPTIONS = "/dashboard/api/recovery"


def enable_secret(monkeypatch):
    monkeypatch.setattr(app.state, "settings", replace(app.state.settings, secret_key="fixture-secret-" * 4))


def device_ref(client, owner):
    login(client, owner)
    return client.get(OPTIONS).json()["devices"][0]["id"]


def test_escrow_requires_consent_is_owner_scoped_and_delete_prevents_upload(client, monkeypatch):
    enable_secret(monkeypatch)
    owner, outsider = link_console(client, 7), link_console(client, 8)
    reference = device_ref(client, 7)
    route = f"{OPTIONS}/devices/{reference}"
    forbidden = client.post(UPLOAD, headers=owner, content=KEY.hex())
    assert forbidden.status_code == 409
    assert client.get(UPLOAD, headers=owner).status_code == 404
    assert client.post(route + "/enable").status_code == 204
    assert client.get(UPLOAD, headers=owner).status_code == 204
    assert client.post(f"http://companion.test{UPLOAD}", headers=owner, content=KEY.hex()).status_code == 403
    assert client.post(UPLOAD, headers=outsider, content=KEY.hex()).status_code == 409
    assert client.post(UPLOAD, headers=owner, content=KEY.hex()).status_code == 204
    assert client.get(UPLOAD, headers=owner).status_code == 404
    assert client.post(UPLOAD, headers=owner, content="f" * 64).status_code == 409

    async def stored():
        row = await app.state.db.one("SELECT encrypted_recovery_key FROM devices WHERE telegram_id=?", (7,))
        return row["encrypted_recovery_key"]

    ciphertext = client.portal.call(stored)
    assert len(ciphertext) == 61 and KEY not in ciphertext and KEY.hex().encode() not in ciphertext
    exported = client.post(route + "/export")
    assert exported.status_code == 200 and f"save_key={KEY.hex()}" in exported.text
    assert exported.headers["Cache-Control"] == "no-store"
    assert exported.headers["Content-Disposition"] == 'attachment; filename="config.ini"'
    assert client.portal.call(stored) is None
    assert client.post(route + "/export").status_code == 404
    assert client.get(UPLOAD, headers=owner).status_code == 404

    login(client, 8)
    assert client.post(route + "/export").status_code == 404
    assert client.delete(route + "/key").status_code == 404
    login(client, 7)
    assert client.delete(route + "/key").status_code == 204
    assert client.portal.call(stored) is None
    assert client.post(route + "/export").status_code == 404
    assert client.post(UPLOAD, headers=owner, content=KEY.hex()).status_code == 409


def test_recovery_uses_stored_key_only_when_requested(client, monkeypatch):
    enable_secret(monkeypatch)
    old = link_console(client, 7)
    reference = device_ref(client, 7)
    assert client.post(f"{OPTIONS}/devices/{reference}/enable").status_code == 204
    assert client.post(UPLOAD, headers=old, content=KEY.hex()).status_code == 204

    register(client, old, 1, OLD_ACCOUNT)
    save = upload(client, old)
    new = link_console(client, 7)
    register(client, new, 2, NEW_ACCOUNT)
    profile = next(row for row in client.get(OPTIONS).json()["targets"] if row["name"] == "Profile 2")
    endpoint = f"/dashboard/api/saves/{save}/recover"
    params = {"action": "queue", "profile": profile["id"]}
    assert client.post(endpoint, params=params).status_code == 409
    queued = client.post(endpoint, params={**params, "use_stored": True})
    assert queued.status_code == 200
    package = client.get(f"/sync/restore/{queued.json()['id']}/package", headers=new)
    assert "sce_sys/param.sfo" in unpack_encrypted(package.content)


def test_telegram_recovery_exports_only_owners_key(client, monkeypatch):
    from tests.dashboard_helpers import find_save_button, walk_save_tree

    enable_secret(monkeypatch)
    device = link_console(client, 7)
    reference = device_ref(client, 7)
    assert client.get("/dashboard/recovery-keys").status_code == 200
    assert client.post(f"{OPTIONS}/devices/{reference}/enable").status_code == 204
    assert client.post(UPLOAD, headers=device, content=KEY.hex()).status_code == 204

    async def verify(send, _):
        [kit] = await send(text="/recovery")
        button = find_save_button(kit, "🔑 Выгрузить")
        calls = await send(data=button.callback_data, user=8)
        assert all(KEY.hex() not in (getattr(call, "text", "") or "") for call in calls)
        _, exported = await send(data=button.callback_data)
        assert f"save_key={KEY.hex()}" in exported.text and "Избранное" in exported.text
        delete = find_save_button(kit, "🗑 Удалить")
        _, confirmation = await send(data=delete.callback_data)
        await send(data=find_save_button(confirmation, "Удалить и отключить").callback_data)

    client.portal.call(walk_save_tree, monkeypatch, 7, verify)
    assert client.get(UPLOAD, headers=device).status_code == 404
    assert client.post(f"{OPTIONS}/devices/{reference}/export").status_code == 404


def test_key_transfer_is_device_scoped_acknowledged_and_expires(client, monkeypatch):
    import time

    enable_secret(monkeypatch)
    target = link_console(client, 7)
    other = link_console(client, 8)
    reference = device_ref(client, 7)
    route = f"{OPTIONS}/devices/{reference}/transfer"
    login(client, 8)
    assert client.post(route, content=KEY.hex()).status_code == 404
    login(client, 7)
    assert client.post(route, content=KEY.hex()).status_code == 204
    assert client.post(route, content=KEY.hex()).status_code == 409
    receive = "/devices/recovery-transfer"
    assert client.get(receive, headers=other).status_code == 204
    packet = client.get(receive, headers=target)
    assert packet.status_code == 200 and packet.headers["cache-control"] == "no-store"
    ticket, key = packet.text.split("\n")
    assert key == KEY.hex()
    ack = f"{receive}/{ticket}/ack"
    assert client.post(ack, headers=other).status_code == 204
    assert client.get(receive, headers=target).text == packet.text
    assert client.post(ack, headers=target).status_code == 204
    assert client.get(receive, headers=target).status_code == 204
    assert client.get(UPLOAD, headers=target).status_code == 404

    from server.main import app

    async def check_expiry():
        async with app.state.db.lock:
            row = await app.state.db.one("SELECT encrypted_key, expires_at FROM recovery_transfers", ())
            assert KEY not in row["encrypted_key"] and 895 <= row["expires_at"] - int(time.time()) <= 900
            await app.state.db.connection.execute("UPDATE recovery_transfers SET expires_at=0")

    assert client.post(route, content=KEY.hex()).status_code == 204
    client.portal.call(check_expiry)
    assert client.get(receive, headers=target).status_code == 204
    client.portal.call(app.state.db.expire_recovery_transfers, int(time.time()))
    assert client.portal.call(app.state.db.one, "SELECT 1 FROM recovery_transfers", ()) is None
