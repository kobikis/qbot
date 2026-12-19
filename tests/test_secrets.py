import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.settings import Settings
from support.clients import FakeClock
from support.fakes import MemorySecretStore

VALUE = "sk-ant-api03-pasted-value"


def test_no_secrets_at_first(owner: TestClient) -> None:
    assert owner.get("/api/secrets").json() == []


def test_a_pasted_secret_goes_to_the_store_and_only_its_name_comes_back(
    owner: TestClient, secret_store: MemorySecretStore, clock: FakeClock
) -> None:
    response = owner.put("/api/secrets/anthropic-api-key", json={"value": VALUE})

    assert response.status_code == 200
    assert response.json() == {
        "name": "anthropic-api-key",
        "updatedAt": "2026-12-19T09:00:00+00:00",
    }
    assert secret_store.values == {"anthropic-api-key": VALUE}
    listed = owner.get("/api/secrets")
    assert listed.json() == [
        {"name": "anthropic-api-key", "updatedAt": "2026-12-19T09:00:00+00:00"}
    ]
    assert VALUE not in listed.text


def test_pasting_again_replaces_the_value(
    owner: TestClient, secret_store: MemorySecretStore
) -> None:
    owner.put("/api/secrets/slack-bot-token", json={"value": "xoxb-1"})
    owner.put("/api/secrets/slack-bot-token", json={"value": "xoxb-2"})

    assert secret_store.values == {"slack-bot-token": "xoxb-2"}
    assert len(owner.get("/api/secrets").json()) == 1


def test_deleting_a_secret_removes_it_from_the_store_and_the_list(
    owner: TestClient, secret_store: MemorySecretStore
) -> None:
    owner.put("/api/secrets/slack-bot-token", json={"value": "xoxb-1"})

    assert owner.delete("/api/secrets/slack-bot-token").status_code == 204

    assert secret_store.values == {}
    assert owner.get("/api/secrets").json() == []


def test_a_bad_name_is_refused(owner: TestClient, secret_store: MemorySecretStore) -> None:
    response = owner.put("/api/secrets/Bad%20Name", json={"value": VALUE})

    assert response.status_code == 400
    assert "lowercase letters, digits and dashes" in response.json()["detail"]
    assert secret_store.values == {}


def test_a_bad_value_is_refused_without_repeating_it(owner: TestClient) -> None:
    response = owner.put("/api/secrets/x-token", json={"value": f"{VALUE}\nsecond line"})

    assert response.status_code == 400
    assert response.json() == {"detail": "A secret must be one line of text."}


def test_a_malformed_body_is_refused_without_repeating_it(owner: TestClient) -> None:
    response = owner.put("/api/secrets/x-token", json={"value": [VALUE], "extra": VALUE})

    assert response.status_code == 422
    assert VALUE not in response.text


def test_a_secret_is_never_logged(owner: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    owner.put("/api/secrets/anthropic-api-key", json={"value": VALUE})
    owner.put("/api/secrets/x-token", json={"value": f"{VALUE}\n"})

    assert VALUE not in caplog.text


def test_secrets_need_a_session(client: TestClient, secret_store: MemorySecretStore) -> None:
    assert client.put("/api/secrets/x-token", json={"value": VALUE}).status_code == 401
    assert secret_store.values == {}


def test_a_write_elsewhere_during_the_request_doesnt_fail_it(
    owner: TestClient, secret_store: MemorySecretStore, settings: Settings
) -> None:
    # A running Task saves checkpoints all the time. One that comes while the route runs waits
    # for the route's transaction, which holds the write lock from its start, and lands after.
    saved = secret_store.write
    others: list[threading.Thread] = []

    def other_writer() -> None:
        with Database(settings.db_path).connect() as other:
            other.execute("INSERT INTO secrets (name, updated_at) VALUES ('other', 'x')")

    def write_while_someone_else_writes(name: str, value: str) -> None:
        saved(name, value)
        others.append(threading.Thread(target=other_writer))
        others[0].start()
        time.sleep(0.05)

    secret_store.write = write_while_someone_else_writes  # type: ignore[method-assign]

    response = owner.put("/api/secrets/anthropic-api-key", json={"value": VALUE})
    others[0].join(5)

    assert response.status_code == 200
    assert {s["name"] for s in owner.get("/api/secrets").json()} >= {"anthropic-api-key", "other"}
