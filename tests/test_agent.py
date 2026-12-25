"""The agent (`qbot.agent`), in-process on the scripted fake model, talking to a real gateway
with no socket: what it reports, its tools, and its checkpointer through the gateway."""

import ast
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

import support.tool_area
from qbot.agent import run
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
from qbot.agent.run import OUT_OF_STEPS, run_task
from qbot.agent.step_limit import MAX_TURNS, WRAP_UP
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


def _request(
    grant: Grant, text: str = "Find my dentist's number", context_tokens: int | None = None
) -> TaskRequest:
    return TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text=text,
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
        context_tokens=context_tokens,
    )


async def _run(
    gateway: Gateway,
    grant: Grant,
    model: Any,
    text: str = "Hi",
    context_tokens: int | None = None,
) -> list[AgentEvent]:
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    client = GatewayClient(grant.key, transport=transport)
    try:
        await run_task(
            _request(grant, text, context_tokens), gateway=client, model=model, emit=emit
        )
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


LONG = "Leaving the policy: " + "ask Michal how, from when, and whether she can come back. " * 8


def _saying(text: str, call_id: str) -> AIMessage:
    """A tool call with words beside it."""
    message = _call("search_notes", call_id, query="dentist")
    return message.model_copy(update={"content": text})


async def test_an_answer_written_before_the_last_tool_call_isnt_lost(gateway: Gateway) -> None:
    # The model wrote its answer beside one more tool call, then only closed: the Owner got the
    # closing words alone. What it says of its next step stays out of the answer.
    model = scripted(_saying("Let me look.", "c1"), _saying(LONG, "c2"), "Added a to-do.")
    events = await _run(gateway, open_task(gateway), model)

    assert events[-1] == AnswerEvent(text=f"{LONG.strip()}\n\nAdded a to-do.")


async def test_an_answer_said_again_at_the_end_is_shown_once(gateway: Gateway) -> None:
    model = scripted(_saying(LONG, "c1"), f"{LONG}\n\nAdded a to-do.")
    events = await _run(gateway, open_task(gateway), model)

    assert events[-1] == AnswerEvent(text=f"{LONG}\n\nAdded a to-do.")


async def test_an_earlier_tasks_answer_stays_out_of_the_next_one(gateway: Gateway) -> None:
    grant = open_task(gateway)
    await _run(gateway, grant, scripted(_saying(LONG, "c1"), "Added a to-do."))
    events = await _run(gateway, grant, scripted("Nothing was sent."), "Did you send it?")

    assert events[-1] == AnswerEvent(text="Nothing was sent.")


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


async def test_a_long_thread_is_summarised_from_the_models_context(gateway: Gateway) -> None:
    grant = open_task(gateway)
    long_question = "Tell me about Lisbon. " + "Trams and tiles. " * 3000
    await _run(gateway, grant, scripted("Lisbon is lovely."), text=long_question)

    # A Conversation's next Task, on a model whose context the app says is 8,000 tokens: the
    # earlier turns pass 85% of it, so deepagents summarises them before the model's call.
    again = gateway.open("task-2", grant.thread_id, MODEL)
    model = Recording(messages=iter(["You asked about Lisbon.", "Porto is lovely too."]))
    Recording.seen = []
    events = await _run(gateway, again, model, text="And Porto?", context_tokens=8_000)

    assert events == [AnswerEvent(text="Porto is lovely too.")]
    summarise, answer = Recording.seen
    assert any("Trams and tiles." in str(m.content) for m in summarise)
    sent = " ".join(str(m.content) for m in answer)
    assert "You asked about Lisbon." in sent
    assert "Trams and tiles." not in sent
    assert "And Porto?" in sent


async def test_a_thread_within_the_models_context_is_sent_whole(gateway: Gateway) -> None:
    grant = open_task(gateway)
    long_question = "Tell me about Lisbon. " + "Trams and tiles. " * 3000
    await _run(gateway, grant, scripted("Lisbon is lovely."), text=long_question)

    again = gateway.open("task-2", grant.thread_id, MODEL)
    model = Recording(messages=iter(["Porto is lovely too."]))
    Recording.seen = []
    await _run(gateway, again, model, text="And Porto?", context_tokens=200_000)

    [answer] = Recording.seen
    assert any("Trams and tiles." in str(m.content) for m in answer)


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


def _searches(count: int) -> list[AIMessage]:
    return [_call("search_notes", f"c{n}", query="dentist") for n in range(count)]


async def test_once_its_steps_are_used_the_model_is_told_to_answer_now(gateway: Gateway) -> None:
    # qbot#76: a Task that would keep calling tools gets MAX_TURNS turns, then must answer.
    model = Recording(messages=iter([*_searches(MAX_TURNS), "Found some of it."]))
    Recording.seen = []
    events = await _run(gateway, open_task(gateway), model)

    assert events[-1] == AnswerEvent(text="Found some of it.")
    assert len(Recording.seen) == MAX_TURNS + 1
    assert str(Recording.seen[-1][-1].content) == WRAP_UP
    assert all(WRAP_UP not in str(m.content) for m in Recording.seen[-2])


async def test_tool_calls_made_after_the_steps_are_used_are_dropped(gateway: Gateway) -> None:
    grant = open_task(gateway)
    last = AIMessage(
        content=[{"type": "text", "text": "Prices so far: 555."}],
        tool_calls=[{"name": "search_notes", "args": {"query": "more"}, "id": "late"}],
    )
    events = await _run(gateway, grant, scripted(*_searches(MAX_TURNS), last))

    assert events[-1] == AnswerEvent(text="Prices so far: 555.")
    assert events.count(StepEvent(tool="search_notes")) == MAX_TURNS


async def test_a_task_out_of_steps_with_no_answer_says_so(gateway: Gateway) -> None:
    events = await _run(gateway, open_task(gateway), scripted(*_searches(MAX_TURNS + 1)))

    assert events[-1] == FailedEvent(reason=OUT_OF_STEPS)


async def test_the_graphs_own_limit_is_told_in_plain_words(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The backstop, should a run pass the graph's limit before the step budget ends it.
    monkeypatch.setattr(run, "RECURSION_LIMIT", 12)
    events = await _run(gateway, open_task(gateway), scripted(*_searches(10), "Done."))

    assert events[-1] == FailedEvent(reason=OUT_OF_STEPS)


def test_the_graphs_limit_leaves_room_for_every_turn() -> None:
    # About 5 graph steps a turn (the model, the tools, the middleware's hooks around them).
    assert run.RECURSION_LIMIT >= 6 * MAX_TURNS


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
