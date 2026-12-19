"""The Owner's `todo …` and `todos` in the chat: answered by the app, never by the model. The web
chat sends a message to /api/commands first; Slack and Telegram call the same commands."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from qbot.commands import CommandContext, run_command
from qbot.db import Database
from qbot.settings import Settings
from support.clients import FakeClock


@pytest.fixture(autouse=True)
def jerusalem(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "Asia/Jerusalem")
    # 00:30 on Friday 18 December in Jerusalem, still Thursday in UTC.
    clock.now = datetime(2026, 12, 17, 22, 30, tzinfo=UTC)


def _say(client: TestClient, text: str) -> str | None:
    response = client.post("/api/commands", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()["reply"]


def test_todo_adds_a_to_do_reading_day_words_in_the_owners_time_zone(owner: TestClient) -> None:
    added = _say(owner, "todo Call the bank Friday")
    assert added == "Added to-do #1: Call the bank (due 2026-12-25)"
    assert _say(owner, "todo buy milk") == "Added to-do #2: buy milk"

    [first, second] = owner.get("/api/todos").json()["open"]
    assert (first["text"], first["surface"], first["source"]) == ("Call the bank", "web", "owner")
    assert second["text"] == "buy milk"


def test_the_web_chat_links_the_to_dos_page_under_the_reply(owner: TestClient) -> None:
    response = owner.post("/api/commands", json={"text": "todo buy milk"}).json()

    assert response["see"] == {"label": "To-dos", "path": "/todos"}


def test_todo_says_why_one_isnt_added(owner: TestClient) -> None:
    _say(owner, "todo buy milk")

    assert _say(owner, "todo") == "Couldn't add that to-do: A to-do needs some words."
    assert _say(owner, "todo Buy milk.") == (
        "Couldn't add that to-do: That's already on your to-do list (#1)."
    )


def test_todos_lists_the_open_ones_overdue_first_without_the_snoozed(owner: TestClient) -> None:
    assert _say(owner, "todos") == 'No open to-dos. Send "todo" and what to do to add one.'
    _say(owner, "todo no date")
    _say(owner, "todo pay rent due 2026-12-01")
    _say(owner, "todo water the plants today")
    snoozed = owner.post("/api/todos", json={"text": "later"}).json()
    owner.post(f"/api/todos/{snoozed['id']}/snooze-next-week")

    assert _say(owner, "/todos") == "\n".join(
        [
            "To-dos (3 open):",
            "#2 pay rent (was due 2026-12-01)",
            "#3 water the plants (due today)",
            "#1 no date",
        ]
    )


def test_todos_lists_at_most_20(owner: TestClient) -> None:
    for number in range(23):
        _say(owner, f"todo thing {number}")

    reply = _say(owner, "todos") or ""

    lines = reply.splitlines()
    assert lines[0] == "To-dos (23 open):"
    assert len(lines) == 22
    assert lines[-1] == "…and 3 more on the To-dos page."


@pytest.mark.parametrize("text", ["todoist sync", "what's on my todo list?", "Tell me a joke"])
def test_anything_else_is_left_for_a_task(owner: TestClient, text: str) -> None:
    assert _say(owner, text) is None
    assert owner.get("/api/todos").json()["open"] == []


def test_slack_and_telegram_run_the_same_commands(settings: Settings, clock: FakeClock) -> None:
    database = Database(settings.db_path)
    database.migrate()
    with database.connect() as db:
        reply = run_command(CommandContext(db=db, now=clock(), surface="telegram"), "todo a b sat")
        row = db.execute("SELECT text, surface FROM todos").fetchone()

    assert reply is not None
    assert reply.text == "Added to-do #1: a b sat"
    assert (row["text"], row["surface"]) == ("a b sat", "telegram")
