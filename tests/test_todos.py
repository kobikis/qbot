"""The Owner's to-dos through the To-dos page's API (ported from software-factory #263, #270):
add, list as Open / Snoozed / Done in the last 7 days, Done, Snooze and Delete."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.deps import writing
from qbot.settings import Settings
from qbot.todos import store
from support.clients import FakeClock

DUE_REFUSAL = (
    "A to-do's due date is a day: YYYY-MM-DD, today, tomorrow, a weekday, next week, "
    "or a date like 25 dec."
)


@pytest.fixture(autouse=True)
def jerusalem(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "Asia/Jerusalem")
    # Thursday 3 December 2026, 07:00 in Jerusalem (05:00 UTC).
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)


def _add(client: TestClient, text: str, due: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"text": text} | ({"due": due} if due is not None else {})
    response = client.post("/api/todos", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _listed(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/todos")
    assert response.status_code == 200, response.text
    return response.json()


def _texts(client: TestClient, group: str) -> list[str]:
    return [todo["text"] for todo in _listed(client)[group]]


def _change(client: TestClient, todo: dict[str, Any], change: str) -> dict[str, Any]:
    response = client.post(f"/api/todos/{todo['id']}/{change}")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_owner_adds_one_in_their_words_with_an_optional_due_date(owner: TestClient) -> None:
    todo = _add(owner, "  Book   the dentist  ", "2026-12-10")

    assert todo == {
        "id": todo["id"],
        "number": 1,
        "text": "Book the dentist",
        "due": "2026-12-10",
        "dueText": "due 2026-12-10",
        "source": "owner",
        "surface": "web",
        "taskId": None,
        "taskText": None,
        "status": "open",
        "createdAt": "2026-12-03T05:00:00+00:00",
        "snoozedUntil": None,
        "doneAt": None,
    }
    assert _listed(owner)["open"] == [todo]


def test_day_words_are_read_as_a_day_in_the_owners_time_zone(
    owner: TestClient, clock: FakeClock
) -> None:
    # 00:30 on Friday 18 December in Jerusalem, still Thursday in UTC.
    clock.now = datetime(2026, 12, 17, 22, 30, tzinfo=UTC)
    dues = [
        _add(owner, text, due)["due"]
        for text, due in [
            ("Call the bank", "friday"),
            ("Pay rent", "tomorrow"),
            ("Renew the passport", "next week"),
            ("Buy a gift", "25 dec"),
            ("Water the plants", "Today"),
        ]
    ]

    assert dues == ["2026-12-25", "2026-12-19", "2026-12-21", "2026-12-25", "2026-12-18"]
    assert _listed(owner)["today"] == "2026-12-18"


def test_day_words_are_read_in_the_owners_time_zone_when_its_behind_utc(
    owner: TestClient, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 21:00 on Thursday 17 December in Los Angeles, already Friday in UTC.
    monkeypatch.setenv("QBOT_TIME_ZONE", "America/Los_Angeles")
    clock.now = datetime(2026, 12, 18, 5, 0, tzinfo=UTC)

    assert _add(owner, "Call the bank", "friday")["due"] == "2026-12-18"
    assert _add(owner, "Pay rent", "today")["due"] == "2026-12-17"


def test_refuses_one_with_no_words_too_long_a_day_that_isnt_one_or_already_on_the_list(
    owner: TestClient,
) -> None:
    _add(owner, "Book the dentist")
    bodies: list[dict[str, Any]] = [
        {"text": "  "},
        {"text": "x" * 201},
        {"text": "Fine", "due": "2026-13-01"},
        {"text": "Fine", "due": "31 feb"},
        {"text": "Fine", "due": "someday"},
        {"text": "book the dentist."},
    ]

    refusals = [owner.post("/api/todos", json=body) for body in bodies]

    assert [r.status_code for r in refusals] == [400] * 6
    assert [r.json()["detail"] for r in refusals] == [
        "A to-do needs some words.",
        "A to-do is at most 200 characters.",
        DUE_REFUSAL,
        DUE_REFUSAL,
        DUE_REFUSAL,
        "That's already on your to-do list (#1).",
    ]


def test_done_snooze_and_delete(owner: TestClient) -> None:
    a, b, c, d = (_add(owner, text) for text in "ABCD")

    done = _change(owner, a, "done")
    tomorrow = _change(owner, b, "snooze-tomorrow")
    next_week = _change(owner, c, "snooze-next-week")
    deleted = owner.delete(f"/api/todos/{d['id']}")

    assert done["status"] == "done"
    assert done["doneAt"] == "2026-12-03T05:00:00+00:00"
    # Thursday 3 December: tomorrow is Friday, next week starts Monday 7 December.
    assert tomorrow["snoozedUntil"] == "2026-12-04"
    assert next_week["snoozedUntil"] == "2026-12-07"
    assert deleted.status_code == 204
    listed = _listed(owner)
    assert [t["text"] for t in listed["open"]] == []
    assert [t["text"] for t in listed["snoozed"]] == ["B", "C"]
    assert [t["text"] for t in listed["done"]] == ["A"]


def test_a_snoozed_to_do_is_open_again_on_the_day_it_was_snoozed_to(
    owner: TestClient, clock: FakeClock
) -> None:
    todo = _add(owner, "Later")
    _change(owner, todo, "snooze-tomorrow")
    assert _texts(owner, "open") == []

    clock.advance(timedelta(days=1))

    assert _texts(owner, "open") == ["Later"]
    assert _texts(owner, "snoozed") == []


def test_a_done_to_do_cant_be_snoozed_and_a_missing_one_cant_be_changed(owner: TestClient) -> None:
    todo = _add(owner, "Finished")
    _change(owner, todo, "done")

    snoozed = owner.post(f"/api/todos/{todo['id']}/snooze-tomorrow")
    missing = owner.post("/api/todos/nope/done")
    unknown = owner.post(f"/api/todos/{todo['id']}/explode")

    assert snoozed.status_code == 400
    assert snoozed.json()["detail"] == "To-do #1 is already done."
    assert missing.status_code == 404
    assert missing.json()["detail"] == "There's no such to-do."
    assert unknown.status_code == 422
    assert owner.delete("/api/todos/nope").status_code == 404


def test_open_ones_list_overdue_first_then_by_due_day_then_those_with_none(
    owner: TestClient,
) -> None:
    _add(owner, "No date")
    _add(owner, "Due later", "2026-12-09")
    _add(owner, "Overdue", "2026-12-01")
    _add(owner, "Due today", "today")

    open_ = _listed(owner)["open"]

    assert [(t["text"], t["dueText"]) for t in open_] == [
        ("Overdue", "was due 2026-12-01"),
        ("Due today", "due today"),
        ("Due later", "due 2026-12-09"),
        ("No date", None),
    ]


def test_a_done_to_do_is_forgotten_7_days_after_it_was_done(
    owner: TestClient, clock: FakeClock
) -> None:
    _change(owner, _add(owner, "Old"), "done")

    clock.advance(timedelta(days=6))
    assert _texts(owner, "done") == ["Old"]
    clock.advance(timedelta(days=2))
    assert _texts(owner, "done") == []


def test_the_same_words_can_be_added_again_once_done_or_after_7_days(
    owner: TestClient, clock: FakeClock
) -> None:
    _change(owner, _add(owner, "Water the plants"), "done")
    _add(owner, "Call the bank")
    assert _add(owner, "Water the plants")["number"] == 3

    clock.advance(timedelta(days=8))

    assert _add(owner, "call the bank")["number"] == 4
    assert _texts(owner, "open") == ["Call the bank", "Water the plants", "call the bank"]


def test_numbers_are_never_reused(owner: TestClient) -> None:
    first = _add(owner, "First")
    owner.delete(f"/api/todos/{first['id']}")

    assert _add(owner, "Second")["number"] == 2


def test_the_list_holds_at_most_200_open(owner: TestClient) -> None:
    for number in range(200):
        _add(owner, f"Thing {number}")

    refused = owner.post("/api/todos", json={"text": "One more"})

    assert refused.status_code == 400
    assert refused.json()["detail"] == (
        "Your to-do list is full: 200 open. Mark some done or delete them first."
    )


def test_a_request_that_read_first_still_writes_after_another_connection_wrote(
    settings: Settings, clock: FakeClock
) -> None:
    # Every API request reads first (the session check), on the connection the route then writes
    # with. A deferred SQLite transaction that read can't write once another connection has
    # committed: it fails at once as "database is locked". A route writes in a fresh transaction.
    database = Database(settings.db_path)
    database.migrate()
    with database.connect() as request:
        request.execute("SELECT count(*) FROM todos").fetchone()  # the session check
        with database.connect() as gateway:
            store.add_from_qbot(gateway, clock(), "task-1", "From the agent", None)

        with writing(request):
            store.add(request, clock(), "From the Owner", None, "web")

    with database.connect() as db:
        assert [todo.text for todo in store.listing(db, clock()).open] == [
            "From the agent",
            "From the Owner",
        ]
