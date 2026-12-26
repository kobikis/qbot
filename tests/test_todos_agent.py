"""qbot's `add_todo` tool: it adds to the Owner's list directly, capped (200 characters, 10 per
Task, 200 open) and deduped over 7 days, and says so in a line under the answer."""

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import discover_tools
from qbot.settings import Settings
from qbot.tasks import external_reads
from qbot.tasks.prompt import area_prompt_parts
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task


@pytest.fixture(autouse=True)
def jerusalem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "Asia/Jerusalem")


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools())


def _call(gateway: Gateway, grant: Grant, **arguments: Any) -> tuple[int, str]:
    with agent_client(gateway, grant) as client:
        response = client.post("/tools/call", json={"name": "add_todo", "arguments": arguments})
    body = response.json()
    return response.status_code, body["content"][0]["text"] if "content" in body else body["detail"]


def _open(gateway: Gateway) -> list[tuple[str, str | None, str]]:
    with gateway.database.connect() as db:
        rows = db.execute(
            "SELECT text, due, source FROM todos WHERE status = 'open' ORDER BY number"
        ).fetchall()
    return [(row["text"], row["due"], row["source"]) for row in rows]


def test_the_agent_is_offered_add_todo_with_its_caps_in_the_schema(gateway: Gateway) -> None:
    [tool] = [tool for tool in gateway.tools.all() if tool.name == "add_todo"]

    assert tool.step == "Adding a to-do"
    assert tool.max_calls_per_task == 10
    assert tool.parameters["properties"]["text"]["maxLength"] == 200
    assert "YYYY-MM-DD" in tool.description


def test_adds_a_to_do_and_says_so_under_the_answer(gateway: Gateway) -> None:
    grant = open_task(gateway)

    status, text = _call(gateway, grant, text="Reply to  Dana\nabout the offsite", due="2027-01-15")
    _call(gateway, grant, text="Pay the electricity bill")

    assert status == 200
    assert text == "Added to-do #1 to the Owner's list (due 2027-01-15)."
    assert _open(gateway) == [
        ("Reply to Dana about the offsite", "2027-01-15", "qbot"),
        ("Pay the electricity bill", None, "qbot"),
    ]
    assert grant.answer_lines == ["Added 1 to-do (due 2027-01-15).", "Added 1 to-do."]


def test_doesnt_add_again_an_open_to_do_with_the_same_words(gateway: Gateway) -> None:
    _call(gateway, open_task(gateway, "task-0"), text="Pay the electricity bill")
    grant = open_task(gateway)

    _, text = _call(gateway, grant, text="pay the  Electricity bill.")

    assert text == "That's already on the Owner's to-do list (#1), so it wasn't added again."
    assert len(_open(gateway)) == 1
    assert grant.answer_lines == ["1 to-do was already on the list."]


def test_a_call_run_again_in_the_same_task_adds_nothing_more_and_says_nothing_more(
    gateway: Gateway,
) -> None:
    # A Task resumed after the agent stopped re-runs the step that was under way.
    grant = open_task(gateway)
    _call(gateway, grant, text="Pay the electricity bill", due="2027-01-15")

    _, text = _call(gateway, grant, text="Pay the electricity bill", due="2027-01-15")

    assert text == "Added to-do #1 to the Owner's list (due 2027-01-15)."
    assert len(_open(gateway)) == 1
    assert grant.answer_lines == ["Added 1 to-do (due 2027-01-15)."]


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        ({"text": "   "}, "A to-do needs some words."),
        ({"text": "Pay", "due": "2027-02-30"}, "The due date isn't a calendar day"),
    ],
)
def test_refuses_one_with_no_words_or_a_day_that_isnt_one(
    gateway: Gateway, arguments: dict[str, Any], words: str
) -> None:
    grant = open_task(gateway)

    status, text = _call(gateway, grant, **arguments)

    assert status == 200
    assert text.startswith(words)
    assert _open(gateway) == []
    assert grant.answer_lines == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"text": "x" * 201},
        {"text": "Pay", "due": "tomorrow"},
        {"text": "Pay", "due": "2027-1-5"},
        {"text": "Pay", "priority": "high"},
    ],
)
def test_arguments_outside_the_schema_are_refused(
    gateway: Gateway, arguments: dict[str, Any]
) -> None:
    status, _ = _call(gateway, open_task(gateway), **arguments)

    assert status == 422
    assert _open(gateway) == []


def test_adds_at_most_10_per_task(gateway: Gateway) -> None:
    grant = open_task(gateway)

    statuses = [_call(gateway, grant, text=f"Item {n}")[0] for n in range(11)]

    assert statuses == [200] * 10 + [429]
    assert len(_open(gateway)) == 10


def test_adds_none_once_the_list_holds_200_open(gateway: Gateway) -> None:
    with gateway.database.connect() as db:
        db.executemany(
            "INSERT INTO todos (id, text, words, source, surface, status, created_at) "
            "VALUES (?, ?, ?, 'owner', 'web', 'open', '2026-12-19T08:00:00+00:00')",
            [(f"id-{n}", f"Thing {n}", f"thing {n}") for n in range(200)],
        )
    grant = open_task(gateway)

    _, text = _call(gateway, grant, text="One more")

    assert text == "The Owner's to-do list is full (200 open), so it wasn't added. Tell the Owner."
    assert grant.answer_lines == ["The to-do list is full (200 open), so 1 wasn't added."]


def _read(gateway: Gateway, grant: Grant) -> str:
    with agent_client(gateway, grant) as client:
        response = client.post("/tools/call", json={"name": "read_todos", "arguments": {}})
    assert response.status_code == 200, response.text
    return response.json()["content"][0]["text"]


def test_reads_the_list_and_what_was_done_lately_so_nothing_is_added_twice(
    gateway: Gateway,
) -> None:
    earlier = open_task(gateway, "task-0")
    _call(gateway, earlier, text="Check the security alert", due="2027-01-15")
    _call(gateway, earlier, text="Pay the electricity bill")
    with gateway.database.connect() as db:
        db.execute("UPDATE todos SET status = 'done', done_at = created_at WHERE text LIKE 'Pay%'")
    grant = open_task(gateway)

    text = _read(gateway, grant)

    assert "Open:\n#1 Check the security alert (due 2027-01-15)" in text
    assert "Done in the last 7 days:\n#2 Pay the electricity bill" in text
    assert grant.read_private
    # qbot wrote them, perhaps from a mail's words.
    with gateway.database.connect() as db:
        assert external_reads.has_read(db, grant.task_id)


def test_an_empty_list_is_no_private_read(gateway: Gateway) -> None:
    grant = open_task(gateway)

    assert _read(gateway, grant) == "The Owner's to-do list is empty."
    assert not grant.read_private


def test_every_tasks_prompt_says_a_dated_to_do_is_how_the_owner_is_reminded(
    gateway: Gateway,
) -> None:
    [part] = [p for p in area_prompt_parts(gateway.database, "task-1") if "add_todo" in p]

    assert "never tell the Owner you can't remind them" in part


def test_the_agent_is_told_to_finish_with_mail_before_it_reads_the_list(gateway: Gateway) -> None:
    # A digest once read the list beside its last mail search, which was then refused.
    [part] = [p for p in area_prompt_parts(gateway.database, "task-1") if "read_todos" in p]
    [tool] = [tool for tool in gateway.tools.all() if tool.name == "read_todos"]

    assert "never call read_todos in the same turn" in part
    assert "finish with them first" in tool.description


def _todo_script(request: TaskRequest) -> BaseChatModel:
    call = {"name": "add_todo", "args": {"text": "Renew the passport", "due": "2027-01-15"}}
    return scripted(
        AIMessage(content="", tool_calls=[call | {"id": "todo-1"}]),
        AIMessage(content="I'll remind you: it's on your to-do list for 15 January."),
    )


def test_a_task_adds_a_to_do_that_names_its_task(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def runner(gateway: Gateway) -> InProcessAgentRunner:
        return InProcessAgentRunner(gateway, _todo_script)

    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        task = _ended(client, client.post("/api/tasks", json={"text": "Remind me"}).json()["id"])
        [todo] = client.get("/api/todos").json()["open"]

    assert task["lines"] == ["Added 1 to-do (due 2027-01-15)."]
    assert [step["text"] for step in task["steps"]] == ["Adding a to-do"]
    assert todo["text"] == "Renew the passport"
    assert (todo["source"], todo["taskId"], todo["taskText"]) == ("qbot", task["id"], "Remind me")


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task didn't end.")
