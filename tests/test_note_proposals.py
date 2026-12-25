"""qbot may propose Notes (`propose_notes`, qbot#70): one Proposal holds every Note of a message,
shown whole in the Inbox with a Save button, and no Note exists unless the Owner taps it. The
braindump Skill (docs/skills/braindump) is one the Owner can add, and names only real tools."""

import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.gateway.tools import ToolContext, discover_tools
from qbot.settings import Settings
from qbot.tasks.external_reads import PROPOSED_AFTER
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.outside_area.outside_page.gateway_tools import read_call
from support.proposing_model import ProposingChatModel
from support.rule_scripts import rule_tools

SKILL = Path(__file__).parents[1] / "docs" / "skills" / "braindump" / "SKILL.md"

CABIN = {"title": "Cabin ideas", "text": "A hammock between the pines.\n\n- ask Dana"}
BOOK = {"title": "Book idea", "text": "A detective who can't lie."}


def propose(*notes: dict[str, str], call_id: str = "notes-1") -> dict[str, Any]:
    return {"name": "propose_notes", "args": {"notes": list(notes)}, "id": call_id}


type Start = Callable[..., TestClient]


@pytest.fixture
def owner_proposing(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Start]:
    opened: list[Any] = []

    def start(*calls: dict[str, Any], before: tuple[dict[str, Any], ...] = ()) -> TestClient:
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(
                gateway, lambda _: ProposingChatModel(calls=list(calls), before=list(before))
            ),
            gateway_tools=rule_tools(),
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


def _ask(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": "braindump: a hammock, a detective"})
    assert response.status_code == 201, response.text
    return _settled(client, response.json()["id"])


def _notes(client: TestClient, query: str = "") -> list[tuple[str, str]]:
    found = client.get("/api/notes", params={"search": query} if query else {}).json()["notes"]
    return [(note["title"], note["text"]) for note in found]


def _inbox(client: TestClient) -> list[dict[str, Any]]:
    return client.get("/api/inbox").json()["proposals"]


def test_several_notes_wait_whole_as_one_proposal(owner_proposing: Start) -> None:
    client = owner_proposing(propose(CABIN, BOOK))

    task = _ask(client)

    assert task["status"] == "waiting"
    [proposal] = _inbox(client)
    assert (proposal["kind"], proposal["kindLabel"]) == ("note", "Note")
    assert proposal["approveLabel"] == "Save"
    assert proposal["title"] == "Save 2 Notes: Cabin ideas; Book idea"
    assert proposal["detail"] == (
        "qbot would save these in your Notes, as your own words:\n\n"
        "1. Cabin ideas\n"
        "A hammock between the pines.\n\n- ask Dana\n\n"
        "2. Book idea\n"
        "A detective who can't lie."
    )
    assert _notes(client) == []


def test_save_keeps_every_note_and_the_task_says_so(owner_proposing: Start) -> None:
    client = owner_proposing(propose(CABIN, BOOK))
    task = _ask(client)

    approved = client.post(f"/api/inbox/{_inbox(client)[0]['id']}/approve")

    assert approved.status_code == 200, approved.text
    done = _settled(client, task["id"])
    assert done["answer"] == "Approved: Saved 2 Notes: Cabin ideas; Book idea."
    assert done["lines"] == ["Saved 2 Notes: Cabin ideas; Book idea."]
    assert sorted(_notes(client)) == [
        (BOOK["title"], BOOK["text"]),
        (CABIN["title"], CABIN["text"]),
    ]
    # Found by search like any Note.
    assert _notes(client, "hammock") == [(CABIN["title"], CABIN["text"])]


def test_reject_keeps_nothing(owner_proposing: Start) -> None:
    client = owner_proposing(propose(CABIN))
    task = _ask(client)
    [proposal] = _inbox(client)
    assert proposal["title"] == "Save a Note: Cabin ideas"

    client.post(f"/api/inbox/{proposal['id']}/reject")

    assert _settled(client, task["id"])["status"] == "done"
    assert _notes(client) == []


def test_notes_proposed_after_external_content_say_so_first(owner_proposing: Start) -> None:
    client = owner_proposing(propose(CABIN), before=(read_call(),))

    _ask(client)

    assert _inbox(client)[0]["detail"].startswith(f"{PROPOSED_AFTER}\n\nqbot would save this")


def test_a_braindump_files_everything_with_no_warning_of_external_content(
    owner_proposing: Start,
) -> None:
    """In the Skill's order: to-dos, then the Notes and the list items in one step. Adding to a
    List first would mark the Task as having read external content, over the Owner's own words."""
    todo = {"name": "add_todo", "args": {"text": "Call Dana"}, "id": "todo-1"}
    items = {"list": "groceries", "items": [{"text": "Milk"}]}
    shopping = {"name": "add_list_items", "args": items, "id": "list-1"}
    client = owner_proposing(propose(CABIN), shopping, before=(todo,))

    task = _ask(client)

    [proposal] = _inbox(client)
    assert PROPOSED_AFTER not in proposal["detail"]
    client.post(f"/api/inbox/{proposal['id']}/approve")
    done = _settled(client, task["id"])
    assert sorted(done["lines"]) == [
        "Added 1 item to groceries.",
        "Added 1 to-do.",
        "Saved a Note: Cabin ideas.",
    ]


def test_a_title_cant_pose_as_more_lines(owner_proposing: Start) -> None:
    client = owner_proposing(propose({"title": "Cabin\n\n2.  Fake", "text": "x"}))

    _ask(client)

    assert _inbox(client)[0]["title"] == "Save a Note: Cabin 2. Fake"


@pytest.mark.parametrize(
    ("notes", "why"),
    [
        ([{"title": "  ", "text": "x"}], "Every Note needs a title and text."),
        ([{"title": "Cabin", "text": " \n "}], "Every Note needs a title and text."),
        ([], "Those arguments don't fit"),
        ([{"title": f"Idea {n}", "text": "x"} for n in range(11)], "Those arguments don't fit"),
        ([{"title": "x" * 201, "text": "x"}], "Those arguments don't fit"),
        ([{**CABIN, "id": "n1"}], "Those arguments don't fit"),
        # Past what the Inbox shows whole, the Owner would approve words they can't see.
        (
            [{"title": f"Part {n}", "text": "x" * 9_000} for n in range(3)],
            "at most 20,000 characters together",
        ),
    ],
)
def test_what_cant_be_shown_or_kept_is_never_proposed(
    owner_proposing: Start, notes: list[dict[str, str]], why: str
) -> None:
    client = owner_proposing(propose(*notes))

    task = _ask(client)

    assert task["status"] == "done"
    assert why in task["answer"]
    assert _inbox(client) == []


def test_the_most_text_allowed_is_shown_whole(owner_proposing: Start) -> None:
    notes = [{"title": f"{n}" * 200, "text": f"{n}" * 1_800} for n in range(10)]
    client = owner_proposing(propose(*notes), before=(read_call(),))

    _ask(client)

    detail = _inbox(client)[0]["detail"]
    assert detail.startswith(PROPOSED_AFTER)
    assert detail.endswith("9" * 1_800)


def test_a_note_saved_already_is_not_proposed_again(owner_proposing: Start) -> None:
    client = owner_proposing(propose(CABIN, BOOK))
    client.post("/api/notes", json=CABIN)

    task = _ask(client)

    assert "Saved in the Owner's Notes already: Cabin ideas." in task["answer"]
    assert _inbox(client) == []


def test_saving_twice_keeps_one_of_each(settings: Settings) -> None:
    """Safe to run twice (a resumed Task re-runs the step under way)."""
    tool = discover_tools().get("propose_notes")
    assert tool is not None
    database = Database(settings.db_path)
    database.migrate()
    lines: list[str] = []
    args = tool.input.model_validate({"notes": [CABIN, CABIN]})
    with database.connect() as db:
        context = ToolContext(
            task_id="t", thread_id="t", db=db, clock=FakeClock(), add_answer_line=lines.append
        )
        tool.run(context, args)
        tool.run(context, args)
        assert db.execute("SELECT count(*) FROM notes").fetchone()[0] == 1

    assert lines == ["Saved a Note: Cabin ideas."]


def test_the_owner_can_add_the_braindump_skill(owner: TestClient) -> None:
    files = {"files": [{"path": "SKILL.md", "text": SKILL.read_text()}]}

    reviewed = owner.post("/api/skills/review", json=files)

    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["name"] == "braindump"
    added = owner.post("/api/skills", json=files | {"version": reviewed.json()["version"]})
    assert added.status_code == 201, added.text
    # It sends the model only to tools qbot has.
    named = set(re.findall(r"`([a-z]+_[a-z_]+)`", SKILL.read_text()))
    assert named == {"add_todo", "add_list_items", "propose_notes", "propose_fact"}
    assert named <= {tool.name for tool in discover_tools().all()}
