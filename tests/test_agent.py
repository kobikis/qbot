"""The agent (`qbot.agent`), in-process on the scripted fake model, talking to a real gateway
with no socket: what it reports, its tools, and its checkpointer through the gateway."""

import ast
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

import support.tool_area
from qbot.agent.fake_model import ScriptedChatModel, scripted
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import (
    AgentEvent,
    AnswerEvent,
    FailedEvent,
    PlanEvent,
    PlanItem,
    StepEvent,
    TaskRequest,
)
from qbot.agent.run import run_task
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import discover_tools
from qbot.settings import Settings
from support.fakes import MemorySecretStore
from support.gateway import MODEL, make_gateway, open_task

pytestmark = pytest.mark.anyio

AGENT_SRC = Path(__file__).resolve().parents[1] / "src" / "qbot" / "agent"


class Recording(ScriptedChatModel):
    """The scripted model, remembering what it was sent each call."""

    seen: ClassVar[list[list[BaseMessage]]] = []

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools(support.tool_area))


def _request(grant: Grant, text: str = "Find my dentist's number") -> TaskRequest:
    return TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text=text,
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
    )


async def _run(gateway: Gateway, grant: Grant, model: Any, text: str = "Hi") -> list[AgentEvent]:
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    client = GatewayClient(grant.key, transport=transport)
    try:
        await run_task(_request(grant, text), gateway=client, model=model, emit=emit)
    finally:
        await client.aclose()
    return emitted


def _call(name: str, call_id: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


async def test_the_agent_reports_its_plan_its_steps_then_the_answer(gateway: Gateway) -> None:
    model = scripted(
        _call("write_todos", "c1", todos=[{"content": "Look", "status": "in_progress"}]),
        AIMessage(
            content=[{"type": "text", "text": "Found it: "}, {"type": "text", "text": "555"}]
        ),
    )
    events = await _run(gateway, open_task(gateway), model)

    assert events == [
        StepEvent(tool="write_todos"),
        PlanEvent(items=[PlanItem(text="Look", status="in_progress")]),
        AnswerEvent(text="Found it: 555"),
    ]


async def test_the_agent_calls_qbots_tools_through_the_gateway(gateway: Gateway) -> None:
    grant = open_task(gateway)
    model = Recording(
        messages=iter([_call("search_notes", "c1", query="dentist"), "Dr Cohen: 555."])
    )
    Recording.seen = []
    events = await _run(gateway, grant, model)

    assert events == [StepEvent(tool="search_notes"), AnswerEvent(text="Dr Cohen: 555.")]
    result = Recording.seen[1][-1]
    assert isinstance(result, ToolMessage)
    assert "3 notes about dentist" in str(result.content)
    assert grant.calls["search_notes"] == 1
    assert grant.answer_lines == ["Searched notes for dentist."]


async def test_a_refused_tool_call_reaches_the_model_as_words(gateway: Gateway) -> None:
    model = Recording(
        messages=iter([_call("search_notes", "c1", query="dentist", limit="lots"), "Sorry."])
    )
    Recording.seen = []
    await _run(gateway, open_task(gateway), model)

    result = Recording.seen[1][-1]
    assert isinstance(result, ToolMessage)
    assert str(result.content).startswith("Refused: Those arguments don't fit: limit:")


async def test_the_agents_state_is_saved_through_the_gateway_and_a_thread_carries_on(
    gateway: Gateway,
) -> None:
    grant = open_task(gateway)
    await _run(gateway, grant, scripted("Hello! I'm qbot."), text="Hi, I'm Dana")

    # The same thread again (as a resumed Task or a Conversation will be): the model sees it all.
    again = gateway.open("task-2", grant.thread_id, MODEL)
    model = Recording(messages=iter(["You're Dana."]))
    Recording.seen = []
    events = await _run(gateway, again, model, text="Who am I?")

    assert events == [AnswerEvent(text="You're Dana.")]
    said = [str(message.content) for message in Recording.seen[0]]
    assert said[-3:] == ["Hi, I'm Dana", "Hello! I'm qbot.", "Who am I?"]


async def test_another_tasks_key_starts_from_an_empty_thread(gateway: Gateway) -> None:
    await _run(gateway, open_task(gateway, "task-1"), scripted("One."), text="Remember 42")
    model = Recording(messages=iter(["Two."]))
    Recording.seen = []
    await _run(gateway, open_task(gateway, "task-2"), model, text="What number?")

    assert "Remember 42" not in [str(m.content) for m in Recording.seen[0]]


async def test_a_model_that_fails_ends_the_task_with_a_reason(gateway: Gateway) -> None:
    events = await _run(gateway, open_task(gateway), scripted())

    [failed] = events
    assert isinstance(failed, FailedEvent)
    assert failed.reason.startswith("qbot's agent failed: ")


async def test_without_its_key_the_agent_gets_nowhere(gateway: Gateway) -> None:
    grant = open_task(gateway)
    gateway.close(grant)
    events = await _run(gateway, grant, scripted("never"))

    [failed] = events
    assert isinstance(failed, FailedEvent)
    assert "The gateway needs a running Task's key." in failed.reason


def test_the_agents_code_imports_nothing_of_the_app() -> None:
    """Its image holds `qbot.agent` and its dependencies only (docker/agent.Dockerfile), and it
    must not reach the secret store, the database or settings even in-process."""
    for path in AGENT_SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                names = [node.module]
            for name in names:
                if name == "qbot" or name.startswith("qbot."):
                    assert name.startswith("qbot.agent"), f"{path.name} imports {name}"
