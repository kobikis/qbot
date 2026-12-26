"""Tools the model finds when it needs them (`qbot.agent.tool_search`, qbot#80): a searchable
tool isn't given to the model until `tool_search` finds it, then it is an ordinary tool, and
the search never finds one closed after a private read. The agent runs in-process on a scripted
model, against the real gateway."""

from collections.abc import Iterator, Sequence
from typing import Any, ClassVar, override

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.runnables import Runnable

import support.searchable_area
from qbot.agent.fake_model import ScriptedChatModel
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import AgentEvent, AnswerEvent, PausedEvent, StepEvent, TaskRequest
from qbot.agent.run import run_task
from qbot.agent.tool_search import SEARCH_TOOL
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from support.fakes import MemorySecretStore
from support.gateway import MODEL, make_gateway, open_task
from support.searchable_area.charts.gateway_tools import ASKS, CALLS, CHARTS, fake_tool

pytestmark = pytest.mark.anyio

QUOTE, RATING = "charts__get_quote", "charts__get_rating"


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
    return make_gateway(settings, secret_store, tools=discover_tools(support.searchable_area))


def _call(name: str, call_id: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


async def _run(gateway: Gateway, grant: Grant, *script: AIMessage | str) -> list[AgentEvent]:
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    request = TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text="What's NVDA at?",
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
    )
    client = GatewayClient(
        grant.key, transport=httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    )
    try:
        await run_task(request, gateway=client, model=Watching(messages=iter(script)), emit=emit)
    finally:
        await client.aclose()
    return emitted


async def test_a_searchable_tool_is_given_once_the_search_finds_it(gateway: Gateway) -> None:
    events = await _run(
        gateway,
        open_task(gateway),
        _call(SEARCH_TOOL, "s1", query="share price"),
        _call(QUOTE, "c1", text="NVDA"),
        "NVDA is at 140.",
    )

    first, second, third = Watching.tools
    assert SEARCH_TOOL in first
    assert "read_notes" in first
    assert {QUOTE, RATING}.isdisjoint(first)
    assert QUOTE in second
    assert QUOTE in third
    found = Watching.seen[1][-1]
    assert isinstance(found, ToolMessage)
    assert QUOTE in str(found.content)
    assert [f"{QUOTE}: NVDA"] == CALLS
    assert events == [
        StepEvent(tool=SEARCH_TOOL),
        StepEvent(tool=QUOTE),
        AnswerEvent(text="NVDA is at 140."),
    ]


async def test_the_search_names_every_tool_it_can_find(gateway: Gateway) -> None:
    await _run(gateway, open_task(gateway), "Hello.")

    description = Watching.descriptions[SEARCH_TOOL]
    assert f"{QUOTE}. Each call to these waits for the Owner's approval: {RATING}." in description
    assert "read_notes" not in description


async def test_the_search_says_which_tools_wait_for_the_owner_and_lists_them_last(
    gateway: Gateway,
) -> None:
    await _run(
        gateway,
        open_task(gateway),
        # The rating is the better match, and waits for the Owner.
        _call(SEARCH_TOOL, "s1", query="analysts rating share"),
        "Found both.",
    )

    found = str(Watching.seen[1][-1].content)
    assert f"- {QUOTE}: The current price" in found
    assert f"- {RATING} (each call waits for the Owner's approval): Analysts'" in found
    assert found.index(QUOTE) < found.index(RATING)


@pytest.fixture
def crowded(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    """A connection whose best matches for "scrape page" all wait for the Owner, as Firecrawl's
    did, with four that don't matching less well, and one that doesn't match."""
    asks = [
        fake_tool(f"web__job_{n}", "Scrape page.", outbound=CHARTS, searchable=True, proposal=ASKS)
        for n in range(6)
    ]
    plain = [
        fake_tool(
            f"web__read_{n}",
            "Gives the text of one page on the web, as Markdown, by its address." + " More." * n,
            outbound=CHARTS,
            searchable=True,
        )
        for n in range(4)
    ]
    other = fake_tool("web__credits", "What is left to use.", outbound=CHARTS, searchable=True)
    return make_gateway(settings, secret_store, tools=ToolRegistry([*asks, *plain, other]))


async def test_a_search_whose_best_matches_all_wait_also_finds_ones_that_dont(
    crowded: Gateway,
) -> None:
    await _run(
        crowded, open_task(crowded), _call(SEARCH_TOOL, "s1", query="scrape page"), "Found some."
    )

    # The five best stay found; the next three that need no approval come with them.
    loaded = [name for name in Watching.tools[1] if name.startswith("web__")]
    assert sorted(loaded) == [
        *(f"web__job_{n}" for n in range(5)),
        *(f"web__read_{n}" for n in range(3)),
    ]


async def test_a_search_by_a_tools_exact_name_adds_no_others_for_approvals_sake(
    crowded: Gateway,
) -> None:
    await _run(
        crowded, open_task(crowded), _call("web__job_5", "c1", text="qbot.example"), "Found it."
    )

    found = Watching.seen[1][-1]
    assert isinstance(found, ToolMessage)
    assert "web__job_5 (each call waits" in str(found.content)
    assert found.artifact[0] == "web__job_5"
    assert len(found.artifact) <= 5


async def test_a_found_tool_that_needs_approval_still_waits_for_the_owner(
    gateway: Gateway,
) -> None:
    events = await _run(
        gateway,
        open_task(gateway),
        _call(SEARCH_TOOL, "s1", query=RATING),
        _call(RATING, "c1", text="NVDA"),
    )

    assert isinstance(events[-1], PausedEvent)
    assert [action.tool for action in events[-1].interrupts[0].actions] == [RATING]
    assert CALLS == []


async def test_the_search_never_finds_a_tool_closed_after_a_private_read(
    gateway: Gateway,
) -> None:
    await _run(
        gateway,
        open_task(gateway),
        _call("read_notes", "c1", text="broker"),
        _call(SEARCH_TOOL, "s1", query="share price"),
        "I can't fetch quotes after reading your notes.",
    )

    # The quote closed after the private read; the rating, an Ask tool, stays open, as the Owner
    # approves each of its calls (ADR-0004).
    found = Watching.seen[2][-1]
    assert isinstance(found, ToolMessage)
    assert QUOTE not in str(found.content)
    assert RATING in str(found.content)
    assert all(QUOTE not in tools for tools in Watching.tools)


async def test_a_call_to_a_tool_not_loaded_yet_becomes_a_search_for_it(gateway: Gateway) -> None:
    # qbot#82: the model read the name in the description and guessed its arguments.
    events = await _run(
        gateway,
        open_task(gateway),
        _call(QUOTE, "c1", text="NVDA"),
        _call(QUOTE, "c2", text="NVDA"),
        "NVDA is at 140.",
    )

    found = Watching.seen[1][-1]
    assert isinstance(found, ToolMessage)
    assert found.name == SEARCH_TOOL
    assert QUOTE in str(found.content)
    assert QUOTE in Watching.tools[1]
    assert [f"{QUOTE}: NVDA"] == CALLS
    assert events == [
        StepEvent(tool=SEARCH_TOOL),
        StepEvent(tool=QUOTE),
        AnswerEvent(text="NVDA is at 140."),
    ]


async def test_an_ask_tool_not_loaded_yet_asks_nothing_until_it_is(gateway: Gateway) -> None:
    events = await _run(
        gateway, open_task(gateway), _call(RATING, "c1", text="NVDA"), "Found the rating tool."
    )

    assert not any(isinstance(event, PausedEvent) for event in events)
    assert events[-1] == AnswerEvent(text="Found the rating tool.")
    assert CALLS == []


async def test_a_call_to_a_closed_tool_is_refused_not_searched(gateway: Gateway) -> None:
    await _run(
        gateway,
        open_task(gateway),
        _call("read_notes", "c1", text="broker"),
        _call(QUOTE, "c2", text="NVDA"),
        "It's closed.",
    )

    refusal = Watching.seen[2][-1]
    assert isinstance(refusal, ToolMessage)
    assert refusal.name == QUOTE
    assert "a safety rule closed it" in str(refusal.content)
    assert CALLS == ["read_notes: broker"]
