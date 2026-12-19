"""The Owner's `remember …`, `facts` and `forget fact N` in the chat (qbot#11): answered by the
app, never by the model. The web chat sends them to POST /api/tasks like any message; Slack and
Telegram call the same commands (`qbot.chat_commands`)."""

import pytest
from fastapi.testclient import TestClient

from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.db import Database
from qbot.settings import Settings
from support.clients import FakeClock

PRIVACY = (
    "Facts go with every question and can end up in web searches and MCP calls, so don't put "
    "secrets or sensitive details there; keep those in Notes."
)


def _reply(client: TestClient, text: str) -> str:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["open"] == "/settings/facts"
    return body["reply"]


def _refusal(client: TestClient, text: str) -> str:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 400, response.text
    return response.json()["detail"]


def _facts(client: TestClient) -> list[str]:
    return [fact["text"] for fact in client.get("/api/facts").json()["facts"]]


def test_remember_adds_a_fact_says_its_number_and_where_secrets_go(owner: TestClient) -> None:
    owner.post("/api/facts", json={"text": "Answer in Hebrew"})

    reply = _reply(owner, "remember The cabin is in Metula")

    assert reply == f"Remembered: The cabin is in Metula (fact 2)\n{PRIVACY}"
    assert _facts(owner) == ["Answer in Hebrew", "The cabin is in Metula"]
    # No Task: the model never saw it.
    assert owner.get("/api/tasks").json() == []


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        (
            "Remember  the cabin is in Metula\nnear the river",
            "the cabin is in Metula near the river",
        ),
        ("/remember@qbot_bot prices in ILS too", "prices in ILS too"),
    ],
)
def test_remember_reads_its_words_in_any_case_and_from_telegram(
    owner: TestClient, text: str, fact: str
) -> None:
    _reply(owner, text)

    assert _facts(owner) == [fact]


def test_remember_with_nothing_or_too_much_says_why_and_keeps_nothing(owner: TestClient) -> None:
    assert _refusal(owner, "remember") == 'Say what to remember: "remember <fact>".'
    assert _refusal(owner, "remember " + "x" * 301) == (
        "Couldn't remember that: A fact can be at most 300 characters."
    )
    assert _facts(owner) == []


def test_facts_lists_them_numbered_or_says_there_are_none(owner: TestClient) -> None:
    assert _reply(owner, "facts") == (
        'No facts yet. Send "remember <fact>" to add one: it goes with every question you ask.\n'
        f"{PRIVACY}"
    )
    owner.post("/api/facts", json={"text": "My manager is Dana"})
    owner.post("/api/facts", json={"text": "Answer in <Hebrew>"})

    for words in ("facts", "/facts", "Facts?"):
        assert _reply(owner, words) == (
            "Facts (2 of 50), sent with every question:\n"
            "1. My manager is Dana\n"
            "2. Answer in <Hebrew>\n"
            'Send "forget fact 2" to remove one; edit them in Settings → Facts.'
        )


def test_forget_fact_deletes_one_by_its_number(owner: TestClient) -> None:
    owner.post("/api/facts", json={"text": "one"})
    owner.post("/api/facts", json={"text": "two"})

    assert _reply(owner, "forget fact 1") == "Forgot fact 1: one"
    assert _facts(owner) == ["two"]
    assert _refusal(owner, "Forget fact #4") == (
        'There\'s no fact 4: there is 1. Send "facts" to list them.'
    )
    owner.post("/api/facts", json={"text": "three"})
    assert _refusal(owner, "forget fact 9") == (
        'There\'s no fact 9: there are 2. Send "facts" to list them.'
    )


@pytest.mark.parametrize(
    "text",
    [
        "remembering the old days",
        "what facts do you know?",
        "forget fact",
        "forget facts 2",
        "forget everything",
        "rememberx",
        "fact 3",
    ],
)
def test_other_words_go_to_qbot_as_a_task(settings: Settings, text: str) -> None:
    database = Database(settings.db_path)
    database.migrate()

    assert run_chat_command(database, FakeClock(), text) is None


def test_slack_and_telegram_get_the_same_words(settings: Settings) -> None:
    database = Database(settings.db_path)
    database.migrate()
    clock = FakeClock()

    added = run_chat_command(database, clock, "remember Answer in Hebrew", surface="telegram")
    listed = run_chat_command(database, clock, "facts", surface="slack")

    assert added is not None
    assert added.text.startswith("Remembered: Answer in Hebrew (fact 1)")
    assert listed is not None
    assert "1. Answer in Hebrew" in listed.text
    with pytest.raises(ChatCommandRefused, match="no fact 3"):
        run_chat_command(database, clock, "forget fact 3", surface="slack")
