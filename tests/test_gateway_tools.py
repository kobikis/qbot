"""Gateway tools: an area adds one in its own `gateway_tools.py`; the gateway checks every call
strictly against its schema and caps, and words a refusal for the model."""

from typing import Annotated, Any

import pytest
from pydantic import ConfigDict, Field

import support.tool_area
from qbot.gateway import Gateway
from qbot.gateway.tools import (
    Editable,
    GatewayTool,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolDefinitionError,
    ToolInput,
    ToolRegistry,
    ToolResult,
    discover_tools,
)
from qbot.settings import Settings
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools(support.tool_area))


def test_an_areas_gateway_tools_are_found_and_listed_for_the_agent(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        listed = client.post("/tools/list", json={}).json()

    [spec] = listed["tools"]
    assert spec["name"] == "search_notes"
    assert spec["description"] == "Search the Owner's notes."
    assert spec["parameters"]["additionalProperties"] is False
    assert spec["parameters"]["properties"]["query"]["maxLength"] == 50
    assert spec["searchable"] is False
    assert gateway.tools.steps() == {"search_notes": "Searching your notes"}


def test_qbots_own_areas_define_only_safe_tools() -> None:
    # Fails at once if any area's gateway_tools.py breaks a rule GatewayTool checks.
    for tool in discover_tools().all():
        assert tool.parameters.get("additionalProperties") is False


def test_a_tool_call_runs_in_the_app_and_its_result_is_capped(gateway: Gateway) -> None:
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        response = client.post(
            "/tools/call", json={"name": "search_notes", "arguments": {"query": "dentist"}}
        )

    assert response.status_code == 200
    [block] = response.json()["content"]
    assert block["type"] == "text"
    assert block["text"].startswith("3 notes about dentist xxx")
    assert block["text"].endswith("… (cut to 40 characters)")
    assert grant.answer_lines == ["Searched notes for dentist."]


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "dentist", "limit": "3"},  # no coercion
        {"query": "dentist", "limit": 50},  # out of range
        {"query": "x" * 51},  # too long
        {"query": "dentist", "sql": "DROP TABLE notes"},  # unknown field
        {},  # missing field
    ],
)
def test_arguments_that_dont_fit_the_schema_are_refused_without_echoing_them(
    gateway: Gateway, arguments: dict[str, Any]
) -> None:
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        response = client.post("/tools/call", json={"name": "search_notes", "arguments": arguments})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail.startswith("Those arguments don't fit: ")
    assert "DROP TABLE" not in detail
    assert "xxxxx" not in detail
    assert grant.calls["search_notes"] == 0


def test_a_tool_is_refused_past_its_calls_per_task(gateway: Gateway) -> None:
    grant = open_task(gateway)
    call = {"name": "search_notes", "arguments": {"query": "dentist"}}
    with agent_client(gateway, grant) as client:
        statuses = [client.post("/tools/call", json=call).status_code for _ in range(3)]
        refused = client.post("/tools/call", json=call).json()
    with agent_client(gateway, open_task(gateway, "task-2")) as client:
        next_task = client.post("/tools/call", json=call).status_code

    assert statuses == [200, 200, 429]
    assert refused["detail"] == (
        "search_notes has been called its 2 times for this Task. Answer with what you have."
    )
    assert next_task == 200


def test_an_unknown_tool_is_refused(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        response = client.post("/tools/call", json={"name": "run_shell", "arguments": {}})

    assert response.status_code == 404
    assert response.json() == {"detail": "qbot has no tool named run_shell."}


class _Loose(ToolInput):
    model_config = ConfigDict(extra="allow", strict=True)
    text: Annotated[str, Field(max_length=10)]


class _Fine(ToolInput):
    text: Annotated[str, Field(max_length=10)]


class _Uncapped(ToolInput):
    text: str
    count: Annotated[int, Field(le=10)] = 1


def _kind(**changes: Any) -> ProposalKind[Any]:
    return ProposalKind(id="echo", label="Echo", describe=_describe, **changes)


def _run(_: ToolContext, __: Any) -> ToolResult:
    return ToolResult(text="")


def _describe(_: ToolContext, args: Any) -> ProposalText:
    return ProposalText(title="Echo", detail=str(args))


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"name": "Search-Notes"}, "snake_case"),
        ({"input": _Loose}, "strict"),
        ({"max_calls_per_task": 0}, "max_calls_per_task"),
        ({"max_calls_per_task": 1000}, "max_calls_per_task"),
        ({"step": " "}, "a description and a step"),
        ({"proposal": ProposalKind(id="Fact!", label="Fact", describe=_describe)}, "proposal"),
        ({"proposal": ProposalKind(id="fact", label=" ", describe=_describe)}, "proposal"),
        # An editable field is a capped string field of the input, with a label.
        ({"proposal": _kind(editable=Editable(field="nope", label="Text"))}, "editable field"),
        ({"proposal": _kind(editable=Editable(field="text", label=" "))}, "editable field"),
        (
            {"input": _Uncapped, "proposal": _kind(editable=Editable(field="text", label="T"))},
            "editable field",
        ),
        (
            {"input": _Uncapped, "proposal": _kind(editable=Editable(field="count", label="N"))},
            "editable field",
        ),
        # A second approve button has a word of its own.
        ({"proposal": _kind(second="Approve")}, "second button"),
        ({"proposal": _kind(second="Reject")}, "second button"),
        ({"proposal": _kind(second=" ")}, "second button"),
        ({"proposal": _kind(second="x" * 21)}, "second button"),
    ],
)
def test_an_unsafe_tool_definition_stops_qbot_starting(changes: dict[str, Any], words: str) -> None:
    fields: dict[str, Any] = {
        "name": "echo",
        "description": "Echo.",
        "step": "Echoing",
        "input": _Fine,
        "run": _run,
        "max_calls_per_task": 5,
    }
    with pytest.raises(ToolDefinitionError, match=words):
        GatewayTool(**(fields | changes))


def test_a_kind_may_declare_an_editable_field_and_a_second_button() -> None:
    tool = GatewayTool(
        name="echo",
        description="Echo.",
        step="Echoing",
        input=_Fine,
        run=_run,
        max_calls_per_task=5,
        proposal=_kind(second="Keep", editable=Editable(field="text", label="Text")),
    )
    assert tool.edit_cap("text") == 10
    assert tool.spec()["approval"] is True


def test_two_tools_cant_share_a_name() -> None:
    tool = GatewayTool(
        name="echo",
        description="Echo.",
        step="Echoing",
        input=_Fine,
        run=_run,
        max_calls_per_task=5,
    )
    with pytest.raises(ToolDefinitionError, match="Two gateway tools are named echo"):
        ToolRegistry([tool, tool])


def _proposing(name: str, label: str) -> GatewayTool[Any]:
    return GatewayTool(
        name=name,
        description="Echo, once the Owner approves.",
        step="Proposing an echo",
        input=_Fine,
        run=_run,
        max_calls_per_task=5,
        proposal=ProposalKind(id="echo", label=label, describe=_describe),
    )


def test_a_tool_marked_for_approval_tells_the_agent_to_pause_before_it() -> None:
    plain = GatewayTool(
        name="echo",
        description="Echo.",
        step="Echoing",
        input=_Fine,
        run=_run,
        max_calls_per_task=5,
    )
    assert plain.spec()["approval"] is False
    assert _proposing("echo_later", "Echo").spec()["approval"] is True


def test_tools_sharing_a_proposal_kind_share_its_label() -> None:
    ToolRegistry([_proposing("echo_a", "Echo"), _proposing("echo_b", "Echo")])
    with pytest.raises(ToolDefinitionError, match="Proposal kind echo has two labels"):
        ToolRegistry([_proposing("echo_a", "Echo"), _proposing("echo_b", "Shout")])
