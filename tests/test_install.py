import hashlib
import json
from dataclasses import replace
from unittest.mock import AsyncMock

from server.services.client_releases import DOWNLOAD_PATH, PKG, PRX

from .dashboard_helpers import link_console


def publish(storage):
    releases = storage / "releases"
    releases.mkdir()
    prx = b"\x7fELF release fixture"
    pkg = b"installer fixture"
    (releases / PRX).write_bytes(prx)
    (releases / PKG).write_bytes(pkg)
    manifest = {
        "version": "1.1.0",
        "prx_sha256": hashlib.sha256(prx).hexdigest(),
        "prx_size": len(prx),
        "pkg_sha256": hashlib.sha256(pkg).hexdigest(),
        "released_at": "2026-12-06T09:00:00Z",
    }
    (releases / "manifest.json").write_text(json.dumps(manifest))
    return manifest, prx, pkg


def test_install_page_and_package(client):
    assert "Пакет пока не опубликован" in client.get("/install").text
    assert client.get(DOWNLOAD_PATH).status_code == 404

    state = client.app.state
    state.settings = replace(state.settings, installer_pkg_url="https://fallback.test/installer.pkg")
    assert 'href="https://fallback.test/installer.pkg"' in client.get("/dashboard").text
    assert client.get("/install/installer.pkg", follow_redirects=False).headers["location"] == (
        "https://fallback.test/installer.pkg"
    )

    _, _, pkg = publish(state.storage)
    for page in ("/install", "/dashboard"):
        assert f'href="{DOWNLOAD_PATH}"' in client.get(page).text
    response = client.get(DOWNLOAD_PATH)
    assert response.status_code == 200
    assert response.content == pkg
    assert response.headers["content-disposition"] == f'attachment; filename="{PKG}"'
    assert client.head(DOWNLOAD_PATH).content == b""


def test_linked_client_release_and_notification(client):
    state = client.app.state
    headers = link_console(client, 42)
    status = "/api/v1/client/status"
    latest = "/api/v1/client/prx/latest"
    updated = "/api/v1/client/prx/updated"
    assert client.get(status, headers=headers).json() == {}
    assert client.get(latest, headers=headers).status_code == 404
    assert client.get(latest).status_code == 401

    release, prx, _ = publish(state.storage)
    params = {"sha256": release["prx_sha256"]}
    assert client.get(status, headers=headers).json() == {
        "latest_prx_version": release["version"], "latest_prx_sha256": release["prx_sha256"],
    }
    assert client.get(latest, params=params, headers=headers).content == prx
    assert client.get(latest, params={"sha256": "0" * 64}, headers=headers).status_code == 404
    assert client.get("http://companion.test" + latest, headers=headers).status_code == 403

    state.restore_notification_bot = AsyncMock()
    assert client.post(updated, params={"sha256": "0" * 64}, headers=headers).status_code == 409
    state.restore_notification_bot.send_message.assert_not_awaited()
    assert client.post(updated, params=params, headers=headers).status_code == 204
    state.restore_notification_bot.send_message.assert_awaited_once()
    assert state.restore_notification_bot.send_message.call_args.args[0] == 42
    assert state.restore_notification_bot.send_message.call_args.kwargs["disable_notification"] is True
