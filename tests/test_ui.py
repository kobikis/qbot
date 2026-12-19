from pathlib import Path

from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.clients import local_client


def _built_ui(tmp_path: Path) -> Settings:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>qbot</title>")
    (dist / "assets" / "app.js").write_text("console.log('qbot')")
    (tmp_path / "secret.txt").write_text("not for the web")
    return Settings(data_dir=tmp_path / "data", web_dist=dist)


def test_serves_the_built_ui_at_the_root_without_a_session(tmp_path: Path) -> None:
    with local_client(_built_ui(tmp_path)) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "<title>qbot</title>" in response.text


def test_every_page_path_gets_the_ui_so_a_refresh_works(tmp_path: Path) -> None:
    with local_client(_built_ui(tmp_path)) as client:
        assert "<title>qbot</title>" in client.get("/settings/secrets").text
        assert client.get("/assets/app.js").text == "console.log('qbot')"


def test_files_outside_the_ui_are_not_served(tmp_path: Path) -> None:
    with local_client(_built_ui(tmp_path)) as client:
        response = client.get("/assets/%2e%2e/%2e%2e/secret.txt")

    assert "not for the web" not in response.text


def test_the_api_still_answers_beside_the_ui(tmp_path: Path) -> None:
    with local_client(_built_ui(tmp_path)) as client:
        assert client.get("/api/health").json() == {"status": "ok"}


def test_an_unknown_api_path_is_not_found_once_signed_in(owner: TestClient) -> None:
    assert owner.get("/api/nothing-here").status_code == 404


def test_without_a_built_ui_the_root_says_how_to_build_it(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 503
    assert "make web" in response.text
