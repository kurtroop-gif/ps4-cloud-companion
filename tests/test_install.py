from server.web import install


def test_install_page_and_package(client, monkeypatch, tmp_path):
    artifact = tmp_path / "installer.pkg"
    monkeypatch.setattr(install, "PACKAGE", artifact)
    page = client.get("/install")
    assert page.status_code == 200
    assert "Пакет пока не опубликован" in page.text
    assert client.get("/install/installer.pkg").status_code == 404

    artifact.write_bytes(b"installer fixture")
    assert 'href="/install/installer.pkg"' in client.get("/install").text
    response = client.get("/install/installer.pkg")
    assert response.status_code == 200
    assert response.content == b"installer fixture"
    assert install.PACKAGE_NAME in response.headers["content-disposition"]
