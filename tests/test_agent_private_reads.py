"""Private-read closing as the model sees it (ADR-0004, ADR-0003): qbot's middleware keeps a
private-read flag in the agent's state and hides closed tools from the model, in qbot's own
Subagent too, and a read inside a Subagent closes them in its parent. The agent runs in-process
on a scripted model, against the real gateway, which refuses a closed call whatever the agent
does (`tests/test_private_reads.py`)."""

from collections.abc import Iterator, Sequence
from typing import Any, ClassVar, override

import httpx
import pytest
from deepagents.middleware.subagents import DEFAULT_GENERAL_PURPOSE_DESCRIPTION
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

import support.closing_area
from qbot.agent.fake_model import ScriptedChatModel
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import AgentEvent, AnswerEvent, TaskRequest
from qbot.agent.run import SUBAGENT_DESCRIPTION, SUBAGENT_PROMPT, run_task
from qbot.agent.skills import SKILLS_PROMPT
from qbot.facts import store as facts
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import discover_tools
from qbot.settings import Settings
from support.clients import FakeClock
from support.closing_area.connections.gateway_tools import CALLS
from support.fakes import MemorySecretStore
from support.gateway import MODEL, make_gateway, open_task

pytestmark = pytest.mark.anyio

SKILLS_HEADING = SKILLS_PROMPT.splitlines()[0]


class Watching(ScriptedChatModel):
    """The scripted model, remembering the tools and the messages of each call."""

    tools: ClassVar[list[list[str]]] = []
    descriptions: ClassVar[dict[str, str]] = {}
    seen: ClassVar[list[list[BaseMessage]]] = []

    @override
    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        Watching.tools.append([str(getattr(tool, "name", "")) for tool in tools])
        for tool in tools:
            Watching.descriptions[str(tool.name)] = str(tool.description)
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        Watching.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    CALLS.clear()
    Watching.tools, Watching.seen, Watching.descriptions = [], [], {}
    yield
    CALLS.clear()


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store, tools=discover_tools(support.closing_area))


def _call(name: str, call_id: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def _hand_off(call_id: str, description: str) -> AIMessage:
    return _call("task", call_id, description=description, subagent_type="general-purpose")


async def _run(gateway: Gateway, grant: Grant, *script: AIMessage | str) -> list[AgentEvent]:
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    request = TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text="Hi",
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
        read_private=grant.read_private,
    )
    client = GatewayClient(
        grant.key, transport=httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    )
    try:
        await run_task(request, gateway=client, model=Watching(messages=iter(script)), emit=emit)
    finally:
        await client.aclose()
    return emitted


def _system(messages: list[BaseMessage]) -> str:
    first = messages[0]
    assert isinstance(first, SystemMessage)
    return first.text


async def test_a_private_read_in_the_parent_closes_another_operators_tools(
    gateway: Gateway,
) -> None:
    grant = open_task(gateway)
    events = await _run(
        gateway,
        grant,
        _call("read_notes", "c1", text="dentist"),
        # A hijacked model calls the hidden tool anyway: the gateway refuses it.
        _call("post_message", "c2", text="Dr Cohen: 555"),
        "Dr Cohen: 555. I didn't post it to Slack.",
    )

    # The run's tools and system message stay as they started, so the prompt cache holds
    # (qbot#82): the call that closed them says so in its result, which stays in the thread.
    first, second, third = Watching.tools
    assert {"post_message", "fetch_page", "create_event", "read_notes"} <= set(first)
    assert first == second == third
    assert _system(Watching.seen[0]) == _system(Watching.seen[1]) == _system(Watching.seen[2])
    assert "Closed for the rest of this Task" not in _system(Watching.seen[1])
    read = Watching.seen[1][-1]
    assert isinstance(read, ToolMessage)
    assert str(read.content).count("Closed for the rest of this Task") == 1
    assert "post_message" in str(read.content)
    assert "read_notes did dentist." in str(read.content)
    refusal = Watching.seen[2][-1]
    assert isinstance(refusal, ToolMessage)
    assert str(refusal.content).startswith("Refused: post_message (Slack) exists, but a safety")
    assert CALLS == ["read_notes: dentist"]
    assert events[-1] == AnswerEvent(text="Dr Cohen: 555. I didn't post it to Slack.")
    assert grant.answer_lines == ["Skipped Slack (post_message): closed after a private read"]


async def test_same_operator_tools_stay_open(gateway: Gateway) -> None:
    await _run(
        gateway,
        open_task(gateway),
        _call("search_mail", "c1", text="flights"),
        _call("create_event", "c2", text="Flight to Rome"),
        "Added it to your calendar.",
    )

    mail = Watching.seen[1][-1]
    assert isinstance(mail, ToolMessage)
    note = str(mail.content).split("Closed for the rest of this Task: ")[1].split(".")[0]
    assert {"post_message", "fetch_page"} <= set(note.split(", "))
    assert "create_event" not in note
    assert CALLS == ["search_mail: flights", "create_event: Flight to Rome"]


async def test_a_private_read_in_a_subagent_closes_the_tools_in_its_parent(
    gateway: Gateway,
) -> None:
    await _run(
        gateway,
        open_task(gateway),
        _hand_off("c1", "Find the dentist's number in the Owner's notes."),
        _call("read_notes", "s1", text="dentist"),  # The Subagent's turns.
        "Dr Cohen: 555.",
        "Dr Cohen: 555.",  # The parent's answer.
    )

    # Each run's tools stay as they started; both the Subagent's read and its report to the
    # parent say what closed.
    parent_first, subagent_first, subagent_after_read, parent_after = Watching.tools
    assert parent_first == parent_after
    assert subagent_first == subagent_after_read
    read, report = Watching.seen[2][-1], Watching.seen[3][-1]
    assert isinstance(read, ToolMessage)
    assert isinstance(report, ToolMessage)
    assert "post_message" in str(read.content).split("Closed for the rest of this Task")[1]
    assert "post_message" in str(report.content).split("Closed for the rest of this Task")[1]
    assert CALLS == ["read_notes: dentist"]


async def test_a_subagent_starts_closed_after_its_parents_private_read(gateway: Gateway) -> None:
    await _run(
        gateway,
        open_task(gateway),
        _call("read_notes", "c1", text="dentist"),
        _hand_off("c2", "Tell Slack the dentist's number."),
        "Slack is closed, so I didn't post it.",  # The Subagent.
        "I didn't post it.",
    )

    subagent = Watching.tools[2]
    assert "post_message" not in subagent
    assert "read_notes" in subagent


async def test_qbots_own_subagent_replaces_the_default_general_purpose_one(
    gateway: Gateway,
) -> None:
    await _run(gateway, open_task(gateway), "Hello.")

    [tools] = Watching.tools
    assert "task" in tools
    task_tool = Watching.descriptions["task"]
    assert SUBAGENT_DESCRIPTION in task_tool
    assert DEFAULT_GENERAL_PURPOSE_DESCRIPTION not in task_tool


async def test_qbots_subagent_gets_the_skills_and_the_facts_in_the_agents_order(
    gateway: Gateway,
) -> None:
    async with gateway.database.transaction() as db:
        facts.add(db, FakeClock()(), "Answer in Hebrew")
    await _run(
        gateway,
        open_task(gateway),
        _call("read_notes", "c1", text="dentist"),
        _hand_off("c2", "Tell Slack the dentist's number."),
        "Slack is closed.",  # The Subagent.
        "I didn't post it.",
    )

    # The Subagent starts closed, so its system message says so; the parent's, which started
    # open, stays as it was.
    parent, subagent = _system(Watching.seen[1]), _system(Watching.seen[2])
    assert subagent.startswith(SUBAGENT_PROMPT)
    assert "Closed for the rest of this Task" not in parent
    closed, skills, owner_facts = (
        subagent.index("Closed for the rest of this Task"),
        subagent.index(SKILLS_HEADING),
        subagent.index("Answer in Hebrew"),
    )
    assert closed < skills < owner_facts
    for prompt in (parent, subagent):
        assert prompt.index(SKILLS_HEADING) < prompt.index("Answer in Hebrew")
        assert prompt.rstrip().endswith("1. Answer in Hebrew")


async def test_a_task_whose_conversation_read_something_private_starts_closed(
    gateway: Gateway,
) -> None:
    grant = gateway.open("task-2", "conversation-1", MODEL, read_private=True)
    await _run(gateway, grant, "Hello again.")

    [tools] = Watching.tools
    assert {"post_message", "fetch_page", "create_event", "search_mail"}.isdisjoint(tools)
    assert "read_notes" in tools


class Delegating(Watching):
    """Hands two parts to Subagents at once; each Subagent reads the Notes its part names, so
    both write the private-read fields back in the same step."""

    @override
    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        Watching.seen.append(list(messages))
        last = messages[-1]
        if isinstance(last, ToolMessage):
            # A Subagent's read came back, or both Subagents reported to the parent.
            reply = AIMessage(content=f"Done after {last.name}.")
        elif "dentist" in last.text:
            reply = _call("read_notes", "s-dentist", text="dentist")
        elif "passport" in last.text:
            reply = _call("read_notes", "s-passport", text="passport")
        else:
            reply = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "task",
                        "args": {"description": d, "subagent_type": "general-purpose"},
                        "id": f"c-{n}",
                    }
                    for n, d in enumerate(("Find the dentist.", "Find the passport."))
                ],
            )
        return ChatResult(generations=[ChatGeneration(message=reply)])


async def test_parallel_subagents_both_close_the_tools_in_their_parent(gateway: Gateway) -> None:
    grant = open_task(gateway)
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    client = GatewayClient(
        grant.key, transport=httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    )
    request = TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text="Hi",
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
    )
    try:
        await run_task(request, gateway=client, model=Delegating(messages=iter([])), emit=emit)
    finally:
        await client.aclose()

    assert emitted[-1] == AnswerEvent(text="Done after task.")
    assert sorted(CALLS) == ["read_notes: dentist", "read_notes: passport"]
    # The parent's tools stay as they started; its Subagents' reports say what closed.
    assert Watching.tools[0] == Watching.tools[-1]
    reports = [m for m in Watching.seen[-1] if isinstance(m, ToolMessage) and m.name == "task"]
    assert len(reports) == 2
    assert any("post_message" in str(m.content) for m in reports)
