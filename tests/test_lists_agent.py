"""The agent and the Owner's Lists (qbot#10): it adds items straight to a List, capped and tagged
as its own, and says so under the answer; a changed value is a Proposal the Owner approves in the
Inbox; it ticks and unticks items, and never removes or deletes. A List holding its items
counts as external content for a Task that reads it."""

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import discover_tools
from qbot.lists import chat, store
from qbot.settings import Settings
from qbot.tasks.external_reads import has_read
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task
from support.proposing_model import proposing

NOW = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools())


def _call(gateway: Gateway, grant: Grant, tool: str, **arguments: Any) -> tuple[int, str]:
    with agent_client(gateway, grant) as client:
        response = client.post("/tools/call", json={"name": tool, "arguments": arguments})
    body = response.json()
    return response.status_code, body["content"][0]["text"] if "content" in body else body["detail"]


def _add(gateway: Gateway, grant: Grant, name: str, *items: dict[str, str]) -> str:
    status, text = _call(gateway, grant, "add_list_items", list=name, items=list(items))
    assert status == 200, text
    return text


def _say(gateway: Gateway, text: str) -> str:
    with gateway.database.connect() as db:
        answered = chat.reply(db, NOW, text)
    assert answered is not None
    return answered.text


def test_the_agent_gets_add_tick_and_a_value_change_to_propose_and_nothing_to_remove(
    gateway: Gateway,
) -> None:
    tools = {tool.name: tool for tool in gateway.tools.all()}
    add, change = tools["add_list_items"], tools["change_list_value"]

    assert add.max_calls_per_task == 5
    assert add.parameters["properties"]["items"]["maxItems"] == 20
    assert (add.proposal, add.private_read) == (None, True)
    assert change.proposal is not None
    assert change.proposal.label == "List value"
    assert not [name for name in tools if "list" in name and name not in {
        "add_list_items", "tick_list_items", "change_list_value"}]  # fmt: skip


def test_adds_items_and_entries_to_a_new_list_tagged_as_the_agents(gateway: Gateway) -> None:
    grant = open_task(gateway)

    text = _add(gateway, grant, "packing", {"text": "passport"}, {"key": "hotel", "text": "03-5"})

    assert text == "Added to packing: passport, hotel."
    assert grant.answer_lines == ["Added 2 items to packing."]
    with gateway.database.connect() as db:
        packing = store.named(db, "packing")
    assert packing is not None
    assert packing.items is not None
    assert [(item.by, item.task_id) for item in packing.items] == [
        ("agent", "task-1"),
        ("agent", "task-1"),
    ]


def test_never_changes_a_value_and_points_the_model_to_the_proposal(gateway: Gateway) -> None:
    _say(gateway, "list phones: bub: 1234")
    _say(gateway, "list groceries: milk")
    grant = open_task(gateway)

    groceries = _add(gateway, grant, "Groceries", {"text": "MILK"}, {"text": "eggs"})
    already = _add(gateway, grant, "groceries", {"text": "milk"})
    phones = _add(gateway, grant, "phones", {"key": "BUB", "text": "0521112233"})

    assert groceries == "Added to groceries: eggs. Already on groceries: MILK."
    assert already == "Already on groceries: milk."
    assert phones == (
        "bub is 1234 on phones, not 0521112233: it wasn't changed. Only the Owner changes a "
        "value: call change_list_value to ask them."
    )
    assert grant.answer_lines == ["Added 1 item to groceries.", "groceries had that already."]
    assert _say(gateway, "list phones bub") == "bub: 1234"


def test_a_resumed_task_adding_again_adds_and_says_nothing_more(gateway: Gateway) -> None:
    grant = open_task(gateway)

    _add(gateway, grant, "packing", {"text": "passport"})
    again = _add(gateway, grant, "packing", {"text": "passport"})

    assert again == "Added to packing: passport."
    assert grant.answer_lines == ["Added 1 item to packing."]
    assert _say(gateway, "list packing") == "packing (1 open)\n☐ passport"


def _tick(gateway: Gateway, grant: Grant, name: str, *items: str, **more: Any) -> str:
    status, text = _call(gateway, grant, "tick_list_items", list=name, items=list(items), **more)
    assert status == 200, text
    return text


def test_ticks_items_by_their_words_and_says_so_under_the_answer(gateway: Gateway) -> None:
    _say(gateway, "list קניה: חלב, לחם, Eggs")
    grant = open_task(gateway)

    text = _tick(gateway, grant, "קניה", "לחם", "eggs")

    assert text == "Ticked on קניה: לחם, Eggs."
    assert grant.answer_lines == ["Ticked לחם, Eggs on קניה."]
    assert _say(gateway, "list קניה") == "קניה (1 open)\n☐ חלב\n☑ לחם\n☑ Eggs"


def test_ticking_again_changes_nothing_and_unticking_opens_it(gateway: Gateway) -> None:
    _say(gateway, "list groceries: milk")
    grant = open_task(gateway)
    _tick(gateway, grant, "groceries", "milk")

    # A Task resumed after the agent stopped runs its last step again.
    assert _tick(gateway, grant, "groceries", "milk") == "Ticked already on groceries: milk."
    assert _say(gateway, "list groceries") == "groceries (0 open)\n☑ milk"

    assert _tick(gateway, grant, "groceries", "milk", done=False) == "Unticked on groceries: milk."
    assert _say(gateway, "list groceries") == "groceries (1 open)\n☐ milk"
    assert grant.answer_lines == ["Ticked milk on groceries.", "Unticked milk on groceries."]


def test_says_what_is_there_when_the_list_or_an_item_isnt(gateway: Gateway) -> None:
    _say(gateway, "list קניה: חלב")
    _say(gateway, "list phones: bub: 1234")
    grant = open_task(gateway)

    no_list = _tick(gateway, grant, "קנייה", "חלב")
    no_item = _tick(gateway, grant, "קניה", "לחם")
    entry = _tick(gateway, grant, "phones", "bub")

    assert no_list == (
        "There's no list named קנייה. Nothing was changed. The Owner's lists: קניה, phones."
    )
    assert no_item == "Not on קניה: לחם. Its items: חלב."
    assert entry == "Not on phones: bub. It has no items to tick."
    assert grant.answer_lines == []
    assert _say(gateway, "list קניה") == "קניה (1 open)\n☐ חלב"


def test_many_ticked_items_are_counted_in_the_line(gateway: Gateway) -> None:
    names = [f"item number {n} of the packing list" for n in range(5)]
    _say(gateway, f"list packing: {', '.join(names)}")
    grant = open_task(gateway)

    _tick(gateway, grant, "packing", *names)

    assert grant.answer_lines == ["Ticked 5 items on packing."]


def test_ticking_a_list_with_the_agents_items_is_reading_external_content(
    gateway: Gateway,
) -> None:
    _add(gateway, open_task(gateway, "task-0"), "packing", {"text": "passport"})
    grant = open_task(gateway)

    _tick(gateway, grant, "packing", "passport")

    assert grant.read_private
    with gateway.database.connect() as db:
        assert has_read(db, grant.task_id)


def test_says_which_limit_stopped_it(gateway: Gateway) -> None:
    for n in range(50):
        _say(gateway, f"list list {n}: x")
    grant = open_task(gateway)

    text = _add(gateway, grant, "one more", {"text": "x"})
    status, refused = _call(gateway, grant, "add_list_items", list="a", items=[{"text": "x" * 201}])

    full = "There are 50 lists already, the most there can be: delete one first."
    assert text == f"Nothing was added to one more: {full} Tell the Owner."
    assert grant.answer_lines == [f"Couldn't add to one more: {full}"]
    assert status == 422
    assert "items.0.text" in refused


def test_a_list_holding_the_agents_items_is_external_content_to_a_task_reading_it(
    gateway: Gateway,
) -> None:
    _say(gateway, "list phones: bub: 0521112233")
    reader = open_task(gateway, "task-reader")

    _, owners = _call(gateway, reader, "search_notes", query="bub")
    with gateway.database.connect() as db:
        assert not has_read(db, "task-reader")
    _add(gateway, open_task(gateway, "task-adder"), "phones", {"key": "dana", "text": "054"})
    later = open_task(gateway, "task-later")
    _, read = _call(gateway, later, "search_notes", query="bub")

    assert owners.endswith("## phones (a list)\nSaved 2026-12-19\n\nbub: 0521112233")
    assert read.endswith("bub: 0521112233\ndana: 054")
    assert "external" not in read
    with gateway.database.connect() as db:
        assert has_read(db, "task-later")
        assert has_read(db, "task-adder")
        assert not has_read(db, "task-reader")


def test_plain_items_read_as_boxes_ticked_or_not(gateway: Gateway) -> None:
    _say(gateway, "list packing: passport, charger")
    with gateway.database.connect() as db:
        packing = store.named(db, "packing")
        assert packing is not None
        assert packing.items is not None
        store.change(db, NOW, packing.id, store.Toggle(packing.items[1].id))

    _, text = _call(gateway, open_task(gateway), "search_notes", query="packing")

    assert text.endswith("## packing (a list)\nSaved 2026-12-19\n\n- [ ] passport\n- [x] charger")


# --- A changed value, proposed and decided in the Inbox ---


@pytest.fixture
def owner_with(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Any]:
    opened: list[Any] = []

    def start(*calls: dict[str, Any]) -> TestClient:
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing(*calls)),
        )
        opened.append(context)
        client = context.__enter__()
        register_owner(client, authenticator)
        return client

    yield start
    for context in opened:
        context.__exit__(None, None, None)


def _change(value: str = "0521112233", key: str = "bub", name: str = "phones") -> dict[str, Any]:
    return {
        "name": "change_list_value",
        "args": {"list": name, "key": key, "value": value},
        "id": "change-1",
    }


def _settled(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] not in {"working", "queued"}:
            return view
        time.sleep(0.02)
    raise AssertionError("The Task kept working.")


def _reply(client: TestClient, text: str) -> str:
    return client.post("/api/tasks", json={"text": text}).json()["reply"]


def test_a_changed_value_waits_in_the_inbox_and_changes_only_on_approve(owner_with: Any) -> None:
    client: TestClient = owner_with(_change())
    _reply(client, "list phones: bub: 1234")

    task = client.post("/api/tasks", json={"text": "Bub's new number is 0521112233"}).json()
    waiting = _settled(client, task["id"])
    [proposal] = client.get("/api/inbox").json()["proposals"]

    assert waiting["status"] == "waiting"
    assert (proposal["kindLabel"], proposal["title"]) == (
        "List value",
        "Change bub from 1234 to 0521112233 in phones?",
    )
    assert proposal["detail"] == (
        "In the list phones, bub is 1234. Approve to change it to 0521112233; Reject to keep it."
    )
    assert _reply(client, "list phones bub") == "bub: 1234"

    client.post(f"/api/inbox/{proposal['id']}/approve")
    done = _settled(client, task["id"])

    assert done["answer"] == "Approved: Changed bub from 1234 to 0521112233 in phones."
    assert done["lines"] == ["Changed bub from 1234 to 0521112233 in phones."]
    assert _reply(client, "list phones bub") == "bub: 0521112233"


def test_a_rejected_value_stays(owner_with: Any) -> None:
    client: TestClient = owner_with(_change())
    _reply(client, "list phones: bub: 1234")
    task = client.post("/api/tasks", json={"text": "Bub's new number"}).json()
    _settled(client, task["id"])
    [proposal] = client.get("/api/inbox").json()["proposals"]

    client.post(f"/api/inbox/{proposal['id']}/reject")

    assert _settled(client, task["id"])["status"] == "done"
    assert _reply(client, "list phones bub") == "bub: 1234"


def test_a_value_change_for_no_such_key_never_reaches_the_inbox(owner_with: Any) -> None:
    client: TestClient = owner_with(_change(key="dana"))
    _reply(client, "list phones: bub: 1234")

    task = client.post("/api/tasks", json={"text": "Dana's number"}).json()
    done = _settled(client, task["id"])

    assert done["status"] == "done"
    assert "phones has no key dana: add it with add_list_items." in done["answer"]
    assert client.get("/api/inbox").json()["proposals"] == []
