from pathlib import Path

from fastapi.testclient import TestClient

from qbot.app import create_app


def test_serves_the_built_ui_at_the_root(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<title>qbot</title>")
    client = TestClient(create_app(web_dist=tmp_path))

    response = client.get("/")

    assert response.status_code == 200
    assert "<title>qbot</title>" in response.text


def test_api_still_answers_beside_the_ui(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<title>qbot</title>")
    client = TestClient(create_app(web_dist=tmp_path))

    assert client.get("/api/health").json() == {"status": "ok"}


def test_without_a_built_ui_the_root_says_how_to_build_it(tmp_path: Path) -> None:
    client = TestClient(create_app(web_dist=tmp_path / "missing"))

    response = client.get("/")

    assert response.status_code == 503
    assert "make web" in response.text
