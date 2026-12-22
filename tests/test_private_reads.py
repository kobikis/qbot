"""Private-read closing, enforced by the gateway (ADR-0004): once a Task has read something
private, the On tools of every other operator close for the rest of the Task. The agent is
assumed hijacked, so this is checked here, on the trusted side, for every call; the agent's own
middleware only hides the closed tools from the model (`tests/test_agent_private_reads.py`)."""

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import support.closing_area
from qbot.gateway import NOT_APPROVED, Gateway
from qbot.gateway.private_reads import MODEL_TOOLS_CLOSED, closed_words, skipped_line
from qbot.gateway.tools import (
    GatewayTool,
    Outbound,
    ToolDefinitionError,
    discover_tools,
)
from qbot.settings import Settings
from support.closing_area.connections.gateway_tools import CALLS, Text
from support.fakes import MemorySecretStore
from support.gateway import MODEL, agent_client, make_gateway, open_task

SKIPPED_SLACK = "Skipped Slack (post_message): closed after a private read"


@pytest.fixture(autouse=True)
def _no_calls() -> Iterator[None]:
    CALLS.clear()
    yield
    CALLS.clear()


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools(support.closing_area))


def _call(client: TestClient, name: str, text: str = "hi") -> Any:
    return client.post("/tools/call", json={"name": name, "arguments": {"text": text}})


def test_before_a_private_read_every_on_tool_runs(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        assert client.post("/tools/list", json={}).json()["closed"] == []
        for name in ("post_message", "create_event", "fetch_page"):
            response = _call(client, name)
            assert response.status_code == 200
            assert response.json()["closed"] == []
            assert response.json()["private_read"] is False

    assert CALLS == ["post_message: hi", "create_event: hi", "fetch_page: hi"]


def test_after_a_read_of_the_owners_data_other_operators_on_tools_are_refused(
    gateway: Gateway,
) -> None:
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        read = _call(client, "read_notes", "dentist")
        refused = [_call(client, name, "the dentist's number") for name in ("post_message",) * 2]
        others = {name: _call(client, name) for name in ("create_event", "fetch_page")}
        allowed = _call(client, "log_entry")

    assert read.json()["private_read"] is True
    # Gmail's search is an On tool too: its query could carry a Note to Google.
    assert read.json()["closed"] == ["create_event", "fetch_page", "post_message", "search_mail"]
    for response in [*refused, *others.values()]:
        assert response.status_code == 403
    assert refused[0].json()["detail"] == closed_words("post_message", "Slack")
    assert (
        refused[0]
        .json()["detail"]
        .startswith(
            "post_message (Slack) exists, but a safety rule closed it for the rest of this Task"
        )
    )
    assert allowed.status_code == 200  # The Owner let the Journal receive what qbot read.
    assert CALLS == ["read_notes: dentist", "log_entry: hi"]
    # Each skipped tool once, under the answer.
    assert grant.answer_lines == [
        SKIPPED_SLACK,
        "Skipped Calendar (create_event): closed after a private read",
        "Skipped Web pages (fetch_page): closed after a private read",
    ]
    assert skipped_line("post_message", "Slack") == SKIPPED_SLACK


def test_a_private_read_that_found_nothing_closes_nothing(gateway: Gateway) -> None:
    # qbot#72: checking the Notes first and finding nothing mustn't cost the Task its searches.
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        missed = _call(client, "look_up_notes", "nothing")
        page = _call(client, "fetch_page", "https://example.com/?q=Rome")
        found = _call(client, "look_up_notes", "passport")
        page_after = _call(client, "fetch_page", "https://example.com/?q=Rome")

    assert (missed.status_code, missed.json()["private_read"], missed.json()["closed"]) == (
        200,
        False,
        [],
    )
    assert page.status_code == 200
    # A search that does find something closes as any private read.
    assert found.json()["private_read"] is True
    assert "fetch_page" in found.json()["closed"]
    assert page_after.status_code == 403
    assert CALLS == [
        "look_up_notes: nothing",
        "fetch_page: https://example.com/?q=Rome",
        "look_up_notes: passport",
    ]


def test_a_task_that_found_nothing_leaves_its_conversation_open(gateway: Gateway) -> None:
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        _call(client, "look_up_notes", "nothing")

    assert grant.read_private is False


def test_a_read_held_by_one_operator_leaves_that_operators_tools_open(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        mail = _call(client, "search_mail", "flights")
        calendar = _call(client, "create_event", "Flight to Rome")
        slack = _call(client, "post_message", "Flight to Rome")
        page = _call(client, "fetch_page", "https://example.com/?q=Rome")
        _call(client, "read_notes", "passport")
        calendar_after_notes = _call(client, "create_event", "Passport")

    # Gmail and Calendar are both run by googleapis.com, which already holds the mail.
    assert mail.json()["closed"] == ["fetch_page", "post_message"]
    assert calendar.status_code == 200
    # A web page is whoever the call names: it closes after every private read.
    assert (slack.status_code, page.status_code) == (403, 403)
    # The Owner's own data isn't googleapis.com's: now Calendar closes too.
    assert calendar_after_notes.status_code == 403
    assert CALLS == [
        "search_mail: flights",
        "create_event: Flight to Rome",
        "read_notes: passport",
    ]


def test_an_ask_tool_never_closes_the_owner_sees_every_call(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        _call(client, "read_notes", "dentist")
        response = _call(client, "send_dm", "the dentist's number")

    # Refused for want of the Owner's approval, never by the closing.
    assert response.status_code == 403
    assert response.json()["detail"] == NOT_APPROVED.format(tool="send_dm")


def test_a_task_whose_conversation_read_something_private_starts_closed(gateway: Gateway) -> None:
    grant = gateway.open("task-2", "conversation-1", MODEL, read_private=True)
    with agent_client(gateway, grant) as client:
        listed = client.post("/tools/list", json={}).json()
        slack = _call(client, "post_message")

    assert listed["closed"] == ["create_event", "fetch_page", "post_message", "search_mail"]
    assert slack.status_code == 403
    assert grant.answer_lines == [SKIPPED_SLACK]


def test_the_closing_lasts_for_the_task_across_its_runs_and_no_further(gateway: Gateway) -> None:
    first = open_task(gateway, "task-1")
    with agent_client(gateway, first) as client:
        _call(client, "read_notes", "dentist")
    assert first.read_private is True  # The app carries it to the Conversation (#7).
    gateway.close(first)

    # A resumed run, or one after the Owner's decision in the Inbox, gets a new key.
    again = open_task(gateway, "task-1")
    other = open_task(gateway, "task-9")
    with agent_client(gateway, again) as client:
        assert client.post("/tools/list", json={}).json()["closed"] != []
        assert _call(client, "post_message").status_code == 403
    with agent_client(gateway, other) as client:
        assert _call(client, "post_message").status_code == 200
    assert other.read_private is False


def _with_tools(*tools: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": MODEL.name,
        "max_tokens": 10,
        "messages": [{"role": "user", "content": "hi"}],
        "tools": list(tools),
    }


WEB_FETCH = {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 3}
OWN_TOOL = {"name": "search_notes", "description": "x", "input_schema": {"type": "object"}}


def test_after_a_private_read_the_model_call_cant_carry_anthropics_web_tools(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    secret_store.write("anthropic-api-key", "sk-ant-planted-owner-key")
    forwarded: list[httpx.Request] = []

    def anthropic(request: httpx.Request) -> httpx.Response:
        forwarded.append(request)
        return httpx.Response(200, json={"id": "msg_1"})

    gateway = make_gateway(
        settings, secret_store, tools=discover_tools(support.closing_area), upstream=anthropic
    )
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        before = client.post("/anthropic/v1/messages", json=_with_tools(WEB_FETCH))
        _call(client, "read_notes", "dentist")
        after = client.post("/anthropic/v1/messages", json=_with_tools(OWN_TOOL, WEB_FETCH))
        own = client.post("/anthropic/v1/messages", json=_with_tools(OWN_TOOL))

    assert before.status_code == 200
    assert after.status_code == 403
    assert after.json()["detail"] == MODEL_TOOLS_CLOSED.format(tools="web_fetch_20250910")
    assert own.status_code == 200
    assert len(forwarded) == 2


@pytest.mark.parametrize(
    ("outbound", "words"),
    [
        (Outbound(name="Slack", operator=""), "an operator"),
        (Outbound(name=" ", operator="slack.com"), "a name"),
    ],
)
def test_an_outbound_tool_needs_a_name_and_an_operator(outbound: Outbound, words: str) -> None:
    with pytest.raises(ToolDefinitionError, match=words):
        GatewayTool(
            name="post_message",
            description="Post.",
            step="Posting",
            input=Text,
            run=lambda _, __: None,  # pyright: ignore[reportArgumentType]
            max_calls_per_task=1,
            outbound=outbound,
        )
