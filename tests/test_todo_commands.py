"""The Owner's `todo …` and `todos` in the chat: answered by the app, never by the model. The web
chat sends them to POST /api/tasks like any message; Slack and Telegram call the same commands."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.db import Database
from qbot.settings import Settings
from support.clients import FakeClock


@pytest.fixture(autouse=True)
def jerusalem(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "Asia/Jerusalem")
    # 00:30 on Friday 18 December in Jerusalem, still Thursday in UTC.
    clock.now = datetime(2026, 12, 17, 22, 30, tzinfo=UTC)


def _say(client: TestClient, text: str) -> str:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["open"] == "/todos"
    return body["reply"]


def test_todo_adds_a_to_do_reading_day_words_in_the_owners_time_zone(owner: TestClient) -> None:
    added = _say(owner, "todo Call the bank Friday")
    assert added == "Added to-do #1: Call the bank (due 2026-12-25)"
    assert _say(owner, "todo buy milk") == "Added to-do #2: buy milk"

    [first, second] = owner.get("/api/todos").json()["open"]
    assert (first["text"], first["surface"], first["source"]) == ("Call the bank", "web", "owner")
    assert second["text"] == "buy milk"
    assert owner.get("/api/tasks").json() == []


def test_todo_says_why_one_isnt_added(owner: TestClient) -> None:
    _say(owner, "todo buy milk")

    again = owner.post("/api/tasks", json={"text": "todo Buy milk."})

    assert again.status_code == 400
    assert again.json()["detail"] == (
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


def test_todo_on_its_own_lists_them_too(owner: TestClient) -> None:
    assert _say(owner, "Todo") == 'No open to-dos. Send "todo" and what to do to add one.'
    _say(owner, "todo buy milk")

    assert _say(owner, "todo") == _say(owner, "todos") == "To-dos (1 open):\n#1 buy milk"


def test_todos_lists_at_most_20(owner: TestClient) -> None:
    for number in range(23):
        _say(owner, f"todo thing {number}")

    lines = _say(owner, "todos").splitlines()

    assert lines[0] == "To-dos (23 open):"
    assert len(lines) == 22
    assert lines[-1] == "…and 3 more on the To-dos page."


@pytest.mark.parametrize("text", ["todoist sync", "what's on my todo list?"])
def test_other_words_are_left_for_a_task(settings: Settings, clock: FakeClock, text: str) -> None:
    database = Database(settings.db_path)
    database.migrate()

    assert run_chat_command(database, clock, text) is None


def test_slack_and_telegram_run_the_same_commands(settings: Settings, clock: FakeClock) -> None:
    database = Database(settings.db_path)
    database.migrate()

    reply = run_chat_command(database, clock, "todo a b sat", surface="telegram")
    with pytest.raises(ChatCommandRefused, match="already on your to-do list"):
        run_chat_command(database, clock, "todo A B sat", surface="slack")

    assert reply is not None
    assert reply.text == "Added to-do #1: a b sat"
    with database.connect() as db:
        row = db.execute("SELECT text, surface FROM todos").fetchone()
    assert (row["text"], row["surface"]) == ("a b sat", "telegram")
