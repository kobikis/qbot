"""Deciding, as the web Inbox does, what waits for the Owner."""

from typing import Any

import httpx
from fastapi.testclient import TestClient


def waiting_proposal(client: TestClient | httpx.Client) -> dict[str, Any]:
    """The one Proposal that waits."""
    [found] = [p for p in client.get("/api/inbox").json()["proposals"] if p["status"] == "waiting"]
    return found


def approve_waiting(client: TestClient | httpx.Client) -> None:
    response = client.post(f"/api/inbox/{waiting_proposal(client)['id']}/approve")
    assert response.status_code == 200, response.text


def reject_waiting(client: TestClient | httpx.Client) -> None:
    response = client.post(f"/api/inbox/{waiting_proposal(client)['id']}/reject")
    assert response.status_code == 200, response.text
