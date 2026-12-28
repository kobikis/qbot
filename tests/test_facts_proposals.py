"""qbot may propose a Fact (`propose_fact`, qbot#11): the Proposal waits in the Inbox with a
Remember button, and nothing is kept unless the Owner taps it."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.facts.gateway_tools import ProposeFact
from qbot.facts.gateway_tools import tools as fact_tools
from qbot.gateway.tools import ToolContext, ToolResult
from qbot.inbox.store import ProposalView
from qbot.settings import Settings
from qbot.slack import render
from qbot.tasks.runner import InProcessAgentRunner
from qbot.telegram import words
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.proposing_model import ProposingChatModel
from support.waiting import settled


def propose(call_id: str, text: str, replaces: str | None = None) -> dict[str, Any]:
    args = {"text": text} if replaces is None else {"text": text, "replaces": replaces}
    return {"name": "propose_fact", "args": args, "id": call_id}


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


def _ask(client: TestClient, text: str = "The cabin is in Metula, by the way") -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return settled(client, response.json()["id"])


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
    done = settled(client, task["id"])
    assert done["status"] == "done"
    assert _facts(client) == ["The cabin is in Metula"]
    assert done["answer"] == "Approved: Remembered as fact 1."
    assert done["lines"] == ["Remembered fact 1: The cabin is in Metula"]


def test_no_keeps_nothing(owner_proposing: Callable[..., TestClient]) -> None:
    client = owner_proposing(propose("fact-1", "The cabin is in Metula"))
    task = _ask(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/reject")

    assert settled(client, task["id"])["status"] == "done"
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
    answer = settled(client, task["id"])["answer"]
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


DANA = "My manager is Dana"
NOA = "My manager is Noa"


def _keep(client: TestClient, *facts: str) -> None:
    for fact in facts:
        assert client.post("/api/facts", json={"text": fact}).status_code == 201


def test_a_change_shows_the_fact_as_it_is_and_as_it_would_be_on_every_surface(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(
        propose("fact-1", " My manager\nis Noa", replaces="My manager  is Dana")
    )
    _keep(client, "Answer in Hebrew", DANA)

    assert _ask(client)["status"] == "waiting"

    [proposal] = client.get("/api/inbox").json()["proposals"]
    assert proposal["approveLabel"] == "Remember"
    assert proposal["title"] == "Change to: My manager is Noa"
    assert proposal["detail"] == (
        "qbot would change one of your Facts, which go with every Task.\n\n"
        "Now:\nMy manager is Dana\n\n"
        "Changed to:\nMy manager is Noa\n\n"
        "Facts go with every question and can end up in web searches and MCP calls, so don't "
        "put secrets or sensitive details there; keep those in Notes."
    )
    view = ProposalView.model_validate(proposal)
    _, [_, detail, _] = render.proposal(view, "http://localhost:3100")
    assert detail["elements"][0]["elements"] == [{"type": "text", "text": proposal["detail"]}]
    on_telegram, _ = words.proposal(view)
    assert on_telegram == f"Fact: {proposal['title']}\n\n{proposal['detail']}"


def test_remember_changes_the_fact_in_its_place_even_when_the_list_is_full(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(propose("fact-1", NOA, replaces=DANA))
    others = [f"fact {n}" for n in range(49)]
    _keep(client, others[0], DANA, *others[1:])
    task = _ask(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]
    assert _facts(client) == [others[0], DANA, *others[1:]]

    client.post(f"/api/inbox/{proposal['id']}/approve")

    done = settled(client, task["id"])
    assert _facts(client) == [others[0], NOA, *others[1:]]
    assert done["answer"] == "Approved: Changed fact 2."
    assert done["lines"] == ["Changed fact 2: My manager is Noa"]


def test_reject_leaves_the_fact_as_it_is(owner_proposing: Callable[..., TestClient]) -> None:
    client = owner_proposing(propose("fact-1", NOA, replaces=DANA))
    _keep(client, DANA)
    task = _ask(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/reject")

    assert settled(client, task["id"])["status"] == "done"
    assert _facts(client) == [DANA]


def test_a_change_to_no_fact_or_to_words_already_kept_is_not_proposed(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(
        propose("fact-1", NOA, replaces="My manager is Avi"),
        propose("fact-2", DANA, replaces=DANA),
        propose("fact-3", "Answer in Hebrew", replaces=DANA),
    )
    _keep(client, DANA, "Answer in Hebrew")

    answer = _ask(client)["answer"]

    assert client.get("/api/inbox").json()["proposals"] == []
    assert (
        "The Owner has no Fact with exactly the words in `replaces`. Copy the Fact's words from "
        "your instructions, without its number, or leave `replaces` out to propose a new Fact."
    ) in answer
    assert "That's already fact 1 of the Owner's Facts." in answer
    assert "That's already fact 2 of the Owner's Facts." in answer
    assert _facts(client) == [DANA, "Answer in Hebrew"]


@pytest.mark.parametrize("meanwhile", ["changed", "forgotten"])
def test_a_fact_changed_or_forgotten_meanwhile_is_left_as_it_is(
    owner_proposing: Callable[..., TestClient], meanwhile: str
) -> None:
    client = owner_proposing(propose("fact-1", NOA, replaces=DANA))
    _keep(client, DANA, "Answer in Hebrew")
    task = _ask(client)
    fact = client.get("/api/facts").json()["facts"][0]
    if meanwhile == "changed":
        client.patch(f"/api/facts/{fact['id']}", json={"text": "My manager is Avi"})
    else:
        client.delete(f"/api/facts/{fact['id']}")
    left = _facts(client)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/approve")

    done = settled(client, task["id"])
    assert _facts(client) == left
    assert done["answer"] == (
        "Approved: Nothing was changed: the Fact was changed or forgotten while this waited."
    )
    assert done["lines"] == [
        "Nothing was changed: the Fact was changed or forgotten while this waited"
    ]


def test_new_words_the_owner_added_meanwhile_are_not_kept_twice(
    owner_proposing: Callable[..., TestClient],
) -> None:
    client = owner_proposing(propose("fact-1", NOA, replaces=DANA))
    _keep(client, DANA)
    task = _ask(client)
    _keep(client, NOA)
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/approve")

    done = settled(client, task["id"])
    assert _facts(client) == [DANA, NOA]
    assert done["lines"] == ["Nothing was changed: the new words are already fact 2"]


def test_changing_twice_changes_the_fact_once(settings: Settings) -> None:
    [tool] = fact_tools
    database = Database(settings.db_path)
    database.migrate()
    lines: list[str] = []
    with database.connect() as db:
        context = ToolContext(
            task_id="t", thread_id="t", db=db, clock=FakeClock(), add_answer_line=lines.append
        )
        tool.run(context, ProposeFact(text=DANA))
        lines.clear()
        first = tool.run(context, ProposeFact(text=NOA, replaces=DANA))
        again = tool.run(context, ProposeFact(text=NOA, replaces=DANA))

    assert first == ToolResult(text="Changed fact 1.")
    assert again == ToolResult(text="That's already fact 1.")
    assert lines == ["Changed fact 1: My manager is Noa"]


def test_a_new_facts_arguments_are_as_they_were_before_changes_existed() -> None:
    # The gateway matches an approved call by its arguments as the Inbox kept them, and one
    # waiting since before `replaces` was kept without it.
    assert ProposeFact(text=NOA).model_dump_json() == '{"text":"My manager is Noa"}'
