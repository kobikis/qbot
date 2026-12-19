from fastapi.testclient import TestClient

from qbot.app import create_app


def test_health_says_ok() -> None:
    client = TestClient(create_app())

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
