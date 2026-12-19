"""qbot may propose a Fact (`propose_fact`, qbot#11): the Proposal waits in the Inbox with a
Remember button, and nothing is kept unless the Owner taps it."""

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.facts.gateway_tools import ProposeFact
from qbot.facts.gateway_tools import tools as fact_tools
from qbot.gateway.tools import ToolContext, ToolResult
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.proposing_model import ProposingChatModel


def propose(call_id: str, text: str) -> dict[str, Any]:
    return {"name": "propose_fact", "args": {"text": text}, "id": call_id}


@pytest.fixture
def owner_proposing(
    settings: Settings, authenticator: SoftAuthenticator
) -> Iterator[Callable[..., TestClient]]:
    opened: list[Any] = []

    def start(*calls: dict[str, Any]) -> TestClient:
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(
                gateway, lambda _: ProposingChatModel(calls=list(calls))
            ),
        )
        opened.append(context)
        client = context.__enter__()
        register_owner(client, authenticator)
        return client

    yield start
    for context in opened:
        context.__exit__(None, None, None)


def _settled(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task kept working.")


def _ask(client: TestClient, text: str = "The cabin is in Metula, by the way") -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return _settled(client, response.json()["id"])


def _facts(client: TestClient) -> list[str]:
    return [fact["text"] for fact in client.get("/api/facts").json()["facts"]]


def test_a_proposed_fact_waits_in_the_inbox_with_a_remember_button(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(propose("fact-1", "The cabin is  in\nMetula"))
    client.post("/api/facts", json={"text": "My manager is Dana"})

    task = _ask(client)

    assert task["status"] == "waiting"
    assert _facts(client) == ["My manager is Dana"]
    [proposal] = client.get("/api/inbox").json()["proposals"]
    assert proposal["kind"] == "fact"
    assert proposal["kindLabel"] == "Fact"
    assert proposal["approveLabel"] == "Remember"
    assert proposal["title"] == "Remember: The cabin is in Metula"
    assert proposal["detail"] == (
        "qbot would keep this as fact 2 of your Facts, which go with every Task:\n"
        "The cabin is in Metula\n\n"
        "Facts go with every question and can end up in web searches and MCP calls, so don't "
        "put secrets or sensitive details there; keep those in Notes."
    )


def test_remember_keeps_the_fact_and_the_task_says_so(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(propose("fact-1", "The cabin is in Metula"))
    task = _ask(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    approved = client.post(f"/api/inbox/{proposal['id']}/approve")

    assert approved.status_code == 200, approved.text
    done = _settled(client, task["id"])
    assert done["status"] == "done"
    assert _facts(client) == ["The cabin is in Metula"]
    assert done["answer"] == "Approved: Remembered as fact 1."
    assert done["lines"] == ["Remembered fact 1: The cabin is in Metula"]


def test_no_keeps_nothing(owner_proposing: Callable[..., TestClient]) -> None:
    client = owner_proposing(propose("fact-1", "The cabin is in Metula"))
    task = _ask(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/reject")

    assert _settled(client, task["id"])["status"] == "done"
    assert _facts(client) == []


def test_a_fact_already_kept_or_a_full_list_is_not_proposed(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(
        propose("fact-1", "the cabin is in metula"), propose("fact-2", "Answer in Hebrew")
    )
    client.post("/api/facts", json={"text": "Answer in Hebrew"})

    task = _ask(client)

    # The one it already has never reaches the Inbox; the model is told why.
    [proposal] = client.get("/api/inbox").json()["proposals"]
    assert proposal["title"] == "Remember: the cabin is in metula"
    client.post(f"/api/inbox/{proposal['id']}/approve")
    answer = _settled(client, task["id"])["answer"]
    assert "That's already fact 1 of the Owner's Facts." in answer
    assert _facts(client) == ["Answer in Hebrew", "the cabin is in metula"]


def test_a_full_list_is_not_proposed(owner_proposing: Callable[..., TestClient]) -> None:
    client = owner_proposing(propose("fact-1", "one more"))
    for n in range(50):
        client.post("/api/facts", json={"text": f"fact {n}"})

    task = _ask(client)

    assert client.get("/api/inbox").json()["proposals"] == []
    assert "The Owner has 50 Facts already, the most there can be" in task["answer"]


def test_remembering_twice_keeps_one(settings: Settings) -> None:
    """Safe to run twice (a resumed Task re-runs the step under way): the same words are kept
    once."""
    [tool] = fact_tools
    database = Database(settings.db_path)
    database.migrate()
    lines: list[str] = []
    with database.connect() as db:
        context = ToolContext(
            task_id="t", thread_id="t", db=db, clock=FakeClock(), add_answer_line=lines.append
        )
        first = tool.run(context, ProposeFact(text="Answer in Hebrew"))
        again = tool.run(context, ProposeFact(text="Answer in Hebrew"))

    assert first == ToolResult(text="Remembered as fact 1.")
    assert again == ToolResult(text="That's already fact 1.")
    assert lines == ["Remembered fact 1: Answer in Hebrew"]
