from fastapi.testclient import TestClient


def test_health_says_ok_without_a_session(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
