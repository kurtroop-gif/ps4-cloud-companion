import io
import zipfile

import pytest

from server.main import app
from server.web.auth import COOKIE
from tests.dashboard_helpers import (
    feed_commands,
    find_save_button,
    link_console,
    login,
    upload_game,
    walk_save_tree,
)
from tests.fixtures.saves import SOURCE, make_zip


def test_pin_and_unpin_preserve_versions(client):
    device = client.post("/auth/init", json={"console_name": "Living Room"}).json()
    assert client.portal.call(app.state.db.link_device, device["code"], 42)
    token = client.get("/auth/poll", params={"device_id": device["device_id"]}).json()["api_token"]
    params = {"title_id": SOURCE, "game_name": "Bloodborne"}
    console = {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"}
    blob = b"PS4CS\x01fixture"

    def upload():
        response = client.post("/saves/upload", params=params, content=blob, headers=console)
        assert response.status_code == 201
        return response.json()["id"]

    first = upload()
    login(client, 99)
    assert client.patch(f"/dashboard/api/saves/{first}/pin?pinned=true").status_code == 404
    login(client, 42)
    assert client.cookies.get(COOKIE) != token
    [item] = client.get("/dashboard/api/library").json()["consoles"]
    assert item["console_name"] == "Living Room"
    assert item["id"] != device["device_id"]
    assert client.patch(f"/dashboard/api/saves/{first}/pin?pinned=true").json()["pinned"]

    unpinned = [upload() for _ in range(6)]
    library = client.get("/dashboard/api/library").json()["saves"]
    assert [save["id"] for save in library] == [*reversed(unpinned), first]
    assert library[-1]["pinned"]
    assert client.get(f"/dashboard/api/saves/{first}/download").content == blob
    assert client.get(f"/dashboard/api/saves/{unpinned[0]}/download").status_code == 200

    response = client.patch(f"/dashboard/api/saves/{first}/pin?pinned=false").json()
    assert response["removed"] == [] and not response["pinned"]
    assert client.get(f"/dashboard/api/saves/{first}/download").status_code == 200
    assert len(list((app.state.storage / "42" / SOURCE).iterdir())) == 7



def test_save_labels_in_dashboard_and_telegram(client, monkeypatch):
    device = client.post("/auth/init").json()
    assert client.portal.call(app.state.db.link_device, device["code"], 42)
    token = client.get("/auth/poll", params={"device_id": device["device_id"]}).json()["api_token"]
    headers = {"Authorization": f"Bearer {token}"}
    title_id = "CUSA05574"
    package = b"PS4CS\x01fixture"
    old = client.post("/saves/upload", params={
        "title_id": title_id, "game_name": "Песнь рыцарского сердца - 24/11/2026 0:53:63",
    }, headers=headers, content=package)
    assert old.status_code == 201

    new = client.post("/saves/upload", headers=headers, files={"file": ("save.ps4cs", package)},
                      data={"title_id": title_id, "game_title": "Ведьмак 3: Дикая Охота",
                            "save_subtitle": "Глава <финал>", "dir_name": "Checkpoint.1"})
    assert new.status_code == 201
    assert new.json()["dir_name"] == "Checkpoint.1"
    assert new.json()["save_subtitle"] == "Глава <финал>"

    login(client, 42)
    current, legacy = client.get("/dashboard/api/library").json()["saves"]
    assert current["game_title"] == legacy["game_title"] == "Ведьмак 3: Дикая Охота"
    assert legacy["save_subtitle"] == "Песнь рыцарского сердца"
    async def verify(send, files):
        [top] = await send(text="/saves")
        for key_row in top.reply_markup.inline_keyboard:
            _, games = await send(data=key_row[0].callback_data)
            if not games.reply_markup.inline_keyboard[0][0].text.startswith("🎮"):
                continue
            _, reply = await send(data=games.reply_markup.inline_keyboard[0][0].callback_data)
            if "Глава" in reply.text:
                assert reply.parse_mode == "HTML" and "<b>Глава &lt;финал&gt;</b>" in reply.text
                assert "Игра: Ведьмак 3: Дикая Охота (CUSA05574)" in reply.text
                return
        pytest.fail("Не найдена версия с подзаголовком")

    client.portal.call(walk_save_tree, monkeypatch, 42, verify)



def test_free_retains_branches_and_evicts_oldest_unpinned_game(client, monkeypatch):
    headers = link_console(client, 7)
    games = [f"CUSA{n:05}" for n in range(1, 8)]
    login(client, 7)
    protected = upload_game(client, headers, games[0]).json()["id"]
    assert client.patch(f"/dashboard/api/saves/{protected}/pin?pinned=true").status_code == 200
    for game in games[1:5]:
        assert upload_game(client, headers, game).status_code == 201
    for _ in range(6):
        assert upload_game(client, headers, games[4]).status_code == 201
        assert upload_game(client, headers, games[3]).status_code == 201
    evicted_dir = app.state.storage / "7" / games[1]
    assert list(evicted_dir.iterdir())
    assert upload_game(client, headers, games[5]).status_code == 201
    assert not list(evicted_dir.iterdir())

    library = client.get("/dashboard/api/library").json()
    assert library["plan"] == "free"
    assert [game["title_id"] for game in library["games"]] == [games[i] for i in (5, 3, 4, 2, 0)]
    assert {game["title_id"]: game["save_count"] for game in library["games"]}[games[4]] == 7
    assert sum(save["title_id"] == games[4] for save in client.get("/saves/list", headers=headers).json()) == 7

    monkeypatch.setattr("server.web.routes.PAGE_SIZE", 3)
    url = f"/dashboard/api/games/{games[4]}/saves"
    page = client.get(url).json()
    assert len(page["saves"]) == 3 and page["next"]
    items = page["saves"]
    while page["next"]:
        page = client.get(url, params={"before": page["next"]}).json()
        items.extend(page["saves"])
    assert len({row["id"] for row in items}) == 7

    for game in library["games"]:
        [first, *_] = client.get(f"/dashboard/api/games/{game['title_id']}/saves").json()["saves"]
        assert client.patch(f"/dashboard/api/saves/{first['id']}/pin?pinned=true").status_code == 200
    assert upload_game(client, headers, games[6]).status_code == 409
    assert len(client.get("/dashboard/api/library").json()["games"]) == 5
    assert not list((app.state.storage / "7").glob("*.part"))
    assert not list((app.state.storage / "7" / games[6]).glob("*.ps4cs"))



def test_admin_can_change_plan_and_unlimited_accounts_keep_all_versions(client, monkeypatch):
    admin_headers = link_console(client, 42)
    pro_headers = link_console(client, 7)
    login(client, 7)
    url = "/dashboard/api/admin/users/7/plan"
    assert client.get("/dashboard/api/admin/users").status_code == 403
    assert client.patch(url, json={"plan": "pro"}).status_code == 403
    assert client.portal.call(feed_commands, monkeypatch, [(7, "/setplan 7 pro"), (7, "/users")]) == []

    login(client, 42)
    assert client.patch(url, json={"plan": "admin"}).status_code == 422
    assert client.patch("/dashboard/api/admin/users/99/plan", json={"plan": "pro"}).status_code == 404
    assert client.patch(url, json={"plan": "pro"}).status_code == 204

    monkeypatch.setattr("server.services.quotas.USER_QUOTA", 1)
    games = [f"CUSA{n:05}" for n in range(1, 8)]
    for headers in (admin_headers, pro_headers):
        for game in games:
            assert upload_game(client, headers, game).status_code == 201
        for _ in range(7):
            assert upload_game(client, headers, games[0]).status_code == 201
        assert len(client.get("/saves/list", headers=headers).json()) == 14

    accounts = client.get("/dashboard/api/admin/users").json()["users"]
    assert [(row["telegram_id"], row["role"], row["games"], row["consoles"]) for row in accounts] == [
        (7, "pro", 7, 1), (42, "admin", 7, 1)
    ]
    replies = client.portal.call(feed_commands, monkeypatch, [(42, "/users"), (42, "/setplan 7 free")])
    assert "⭐ Pro" in replies[0].text and "сейвов: 14" in replies[0].text
    assert "👑 Admin" in replies[1].text and not replies[1].reply_markup
    assert "Free" in replies[2].text
    login(client, 7)
    library = client.get("/dashboard/api/library").json()
    assert library["plan"] == "free" and len(library["games"]) == 5
    login(client, 42)
    assert client.patch(url, json={"plan": "pro"}).status_code == 204
    login(client, 7)
    library = client.get("/dashboard/api/library").json()
    assert library["plan"] == "pro" and len(library["games"]) == 7
    assert len(client.get(f"/dashboard/api/games/{games[0]}/saves").json()["saves"]) == 8



def test_console_profiles_isolate_game_branches(client, monkeypatch):
    first = link_console(client, 42)
    second = link_console(client, 42)
    foreign = link_console(client, 43)
    imba = {"ps4_user_id": 1, "ps4_user_name": "IMBA"}
    mara = {"ps4_user_id": 2, "ps4_user_name": "Mara"}
    assert client.post("/devices/profiles", json=[imba]).status_code == 401
    assert client.post("/devices/profiles", headers=first, json=[imba, imba]).status_code == 400
    assert client.post("/devices/profiles", headers=first, json=[imba, mara, {"ps4_user_id": 3, "ps4_user_name": "Пустой"}]).status_code == 204
    assert client.post("/devices/profiles", headers=foreign, json=[mara]).status_code == 204

    ids = {}
    for headers, profile in [(first, imba), (second, {**imba, "ps4_user_name": "Вторая PS4"})]:
        uploaded = client.post("/saves/upload", headers=headers, files={"file": ("save", b"PS4CS\x01fixture")},
                               data={"title_id": SOURCE, "game_name": "Fixture", **profile})
        assert uploaded.status_code == 201, uploaded.text
        ids[profile["ps4_user_name"]] = uploaded.json()["id"]

    placeholder = {**mara, "ps4_user_name": "PS4 00000002"}
    assert client.post("/devices/profiles", headers=first, json=[placeholder]).status_code == 204
    uploaded = client.post("/saves/upload", headers=first,
                           files={"file": ("save", b"PS4CS\x01fixture")},
                           data={"title_id": SOURCE, "game_name": "Fixture", **placeholder})
    assert uploaded.status_code == 201
    assert uploaded.json()["ps4_user_name"] == "Mara"
    ids["Mara"] = uploaded.json()["id"]

    login(client, 42)
    library = client.get("/dashboard/api/library").json()
    assert library["plan"] == "admin"
    branches = {profile["name"]: (console["id"], profile) for console in library["libraries"]
                for profile in console["profiles"]}
    assert set(branches) == {"IMBA", "Mara", "Вторая PS4", "Пустой"}
    assert branches["Пустой"][1]["games"] == []

    for name, save_id in ids.items():
        console, profile = branches[name]
        assert profile["games"][0]["save_count"] == 1
        saves = client.get(f"/dashboard/api/games/{SOURCE}/saves",
                           params={"console_id": console, "ps4_user_id": profile["id"]}).json()["saves"]
        assert [save["id"] for save in saves] == [save_id]
    [reply] = client.portal.call(feed_commands, monkeypatch, [(42, "/saves")])
    labels = [button.text for row in reply.reply_markup.inline_keyboard for button in row]
    assert all(any(name in label for label in labels) for name in branches)
    assert any("Пустой (игр: 0, сейвов: 0)" in label for label in labels)


    login(client, 43)
    assert client.get(f"/dashboard/api/games/{SOURCE}/saves",
                      params={"console_id": branches["IMBA"][0], "ps4_user_id": 1}).status_code == 404



def test_dashboard_safe_download_and_telegram_subtitle_escaping(client, monkeypatch):
    headers = link_console(client, 42)
    subtitle = "<script>alert(1)</script>"
    response = client.post("/saves/upload", headers=headers, data={
        "title_id": SOURCE, "game_name": "Fixture", "save_subtitle": subtitle,
    }, files={"file": ("fixture.zip", make_zip())})
    assert response.status_code == 201
    save_id = response.json()["id"]
    download = client.get(f"/saves/download/{save_id}", headers=headers)
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-type"] == "application/zip"
    assert download.headers["content-disposition"] == f'attachment; filename="{SOURCE}.zip"'
    login(client, 42)
    assert client.get("/dashboard/api/library").json()["saves"][0]["save_subtitle"] == subtitle
    html = client.get("/dashboard").text
    script = client.get("/dashboard/assets/dashboard.js").text
    assert subtitle not in html and subtitle not in script
    assert "el.textContent = text" in script
    async def verify(send, files):
        [top] = await send(text="/saves")
        _, games = await send(data=top.reply_markup.inline_keyboard[0][0].callback_data)
        _, reply = await send(data=games.reply_markup.inline_keyboard[0][0].callback_data)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in reply.text

    client.portal.call(walk_save_tree, monkeypatch, 42, verify)



def test_telegram_save_tree_branch_download_and_ownership(client, monkeypatch):
    from aiogram.methods import AnswerCallbackQuery, EditMessageText

    def send_profile(headers, title, profile, name, slot, body):
        response = client.post("/saves/upload", headers=headers, data={
            "title_id": title, "game_name": "Игра " + title, "dir_name": slot,
            "ps4_user_id": profile, "ps4_user_name": name,
        }, files={"file": ("fixture.ps4cs", body)})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    owner = 42
    first = link_console(client, owner)
    foreign = link_console(client, 7)
    assert client.post("/devices/profiles", headers=first, json=[
        {"ps4_user_id": 10, "ps4_user_name": "IMBA"},
        {"ps4_user_id": 11, "ps4_user_name": "Marusya"},
        {"ps4_user_id": 12, "ps4_user_name": "Пустой"},
    ]).status_code == 204
    title = "CUSA05574"
    content = {send_profile(first, title, 10, "IMBA", f"Slot.{i}", data): data
               for i in range(6) for data in [b"PS4CS\x01" + str(i).encode()]}
    send_profile(first, SOURCE, 10, "IMBA", "Other", b"PS4CS\x01second title")
    send_profile(first, title, 11, "Marusya", "Slot.0", b"PS4CS\x01other profile")
    send_profile(foreign, title, 10, "IMBA", "Slot.0", b"PS4CS\x01foreign owner")

    async def verify(send, files):
        [top] = await send(text="💾 Мои сохранения")
        imba = find_save_button(top, "👤 IMBA")
        assert "(игр: 2, сейвов: 7)" in imba.text
        assert "(игр: 1, сейвов: 1)" in find_save_button(top, "👤 Marusya").text
        _, empty = await send(data=find_save_button(top, "👤 Пустой").callback_data)
        assert "Сохранений пока нет" in empty.text
        _, games = await send(data=imba.callback_data)
        assert isinstance(games, EditMessageText)
        selected = next(row[0] for row in games.reply_markup.inline_keyboard if f"({title})" in row[0].text)
        assert selected.text.endswith("· 6")
        _, accounts = await send(data=find_save_button(games, "⬅️ К аккаунтам").callback_data)
        assert find_save_button(accounts, "👤 IMBA").callback_data == imba.callback_data
        _, saves = await send(data=selected.callback_data)
        assert "Аккаунт: IMBA" in saves.text and f"({title})" in saves.text
        archive_button = saves.reply_markup.inline_keyboard[0][0]
        assert archive_button.text == "📦 Скачать всю ветку (ZIP)"
        assert len([row for row in saves.reply_markup.inline_keyboard if row[0].text.startswith("⬇️")]) == 5
        _, more = await send(data=find_save_button(saves, "▶️").callback_data)
        assert find_save_button(more, "⬇️ Скачать #6")
        assert find_save_button(more, "◀️")
        _, previous = await send(data=find_save_button(more, "⬅️ К играм").callback_data)
        assert any(f"({title})" in row[0].text for row in previous.reply_markup.inline_keyboard)
        callback_ack, queued = await send(data=find_save_button(saves, "📲 На PS4 #1").callback_data)
        assert isinstance(callback_ack, AnswerCallbackQuery)
        assert "поставлен в очередь" in queued.text and f"Запустите на PS4 целевую игру ({title})" in queued.text
        await send(data=find_save_button(more, "⬇️ Скачать #6").callback_data)
        assert files[-1][1] == next(iter(content.values()))
        await send(data=archive_button.callback_data)
        assert files[-1][0] == f"{title}_branch.zip"
        with zipfile.ZipFile(io.BytesIO(files[-1][1])) as archive:
            assert len(archive.namelist()) == 6
            assert {int(name.split("_", 1)[0]): archive.read(name) for name in archive.namelist()} == content
        delivered = len(files)
        for data in (imba.callback_data, selected.callback_data, archive_button.callback_data,
                     find_save_button(saves, "⬇️ Скачать #1").callback_data,
                     find_save_button(saves, "📲 На PS4 #1").callback_data):
            result = await send(data=data, user=7)
            if data == archive_button.callback_data:
                assert "недоступна" in result[-1].text
            else:
                assert isinstance(result[0], AnswerCallbackQuery) and result[0].show_alert
        assert len(files) == delivered

    client.portal.call(walk_save_tree, monkeypatch, owner, verify)
