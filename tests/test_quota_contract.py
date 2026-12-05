from tests.dashboard_helpers import link_console, login, upload_game


def test_quota_is_checked_before_game_eviction(client, monkeypatch):
    monkeypatch.setattr("server.services.quotas.USER_QUOTA", len(b"PS4CS\x01fixture") * 5)
    headers = link_console(client, 7)
    games = [f"CUSA{n:05}" for n in range(1, 7)]
    for title in games[:5]:
        assert upload_game(client, headers, title).status_code == 201
    assert upload_game(client, headers, games[5]).status_code == 413
    assert {row["title_id"] for row in client.get("/saves/list", headers=headers).json()} == set(games[:5])


def test_downgraded_account_can_add_versions_but_not_new_games(client):
    headers = link_console(client, 7)
    login(client, 42)
    plan_url = "/dashboard/api/admin/users/7/plan"
    assert client.patch(plan_url, json={"plan": "pro"}).status_code == 204
    games = [f"CUSA{n:05}" for n in range(1, 8)]
    for title in games[:6]:
        assert upload_game(client, headers, title).status_code == 201
    assert client.patch(plan_url, json={"plan": "free"}).status_code == 204
    assert upload_game(client, headers, games[6]).status_code == 409
    assert upload_game(client, headers, games[0]).status_code == 201
    assert len(client.get("/saves/list", headers=headers).json()) == 6
    assert client.patch(plan_url, json={"plan": "pro"}).status_code == 204
    assert len(client.get("/saves/list", headers=headers).json()) == 7
