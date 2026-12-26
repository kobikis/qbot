"""Tools the model finds when it needs them (qbot#80, ADR-0003 amendment).

Every tool the model is given is sent, whole, on each model call, and an MCP connection may
have a hundred. So a tool the gateway marks `searchable` (an MCP connection's On and Ask tools,
`qbot.mcp.tools`) isn't given up front. The model calls `tool_search` with a few words, and the
best matches become ordinary tools for the rest of the Conversation: LangChain's
ToolSearchMiddleware, searching on the client (BM25 over names and descriptions), so it works on
every model qbot runs on. Its description names every searchable tool, so the model knows what
there is and can search by name.

A call to a searchable tool the model hasn't loaded (it read the name in the description, but
not the arguments) becomes a `tool_search` for that exact name (qbot#82): nothing runs, no
approval is asked for guessed arguments, and the model sees the tool's arguments next turn.

Some tools wait for the Owner's approval at each call, which stops the Task until they answer. The
search says which, in its description and its results, and lists them last. When some of the best
matches wait, it also finds the next best ones that don't, so a tool that can run now isn't
crowded out; it never leaves out a match for waiting.

The search never finds a tool closed after a private read (ADR-0004): its retriever leaves out
what `qbot.agent.private_reads` holds closed. A closed tool stays out of sight until it's found,
like any other searchable tool, so a closing adds nothing to the model's tools. The gateway
refuses a closed call whatever the agent does, and runs only the tools it lists.

qbot's Subagent carries a search of its own (`qbot.agent.run`), over the same tools.
"""

import warnings
from collections.abc import Awaitable, Callable, Mapping, Sequence, Set
from typing import Any, cast, override

from langchain.agents.middleware import (
    AgentMiddleware,
    BM25ToolRetriever,
    ModelRequest,
    ModelResponse,
    ToolSearchMiddleware,
)
from langchain.agents.middleware.tool_search import SearchHit
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, ToolCall
from langchain_core.tools import BaseTool

from qbot.agent.private_reads import closed_now

SEARCH_TOOL = "tool_search"
# How many tools one search loads: each stays loaded for the rest of the Conversation.
FOUND_PER_SEARCH = 5
# How many more it may load that need no approval, one for each found tool that does.
MORE_WITHOUT_APPROVAL = 3


def search_description(names: Sequence[str], needs_approval: Set[str]) -> str:
    """What the model reads about `tool_search`: how to use it, and every tool it can find, those
    that wait for the Owner apart."""
    free = sorted(name for name in names if name not in needs_approval)
    waiting = sorted(name for name in names if name in needs_approval)
    lists = [f"The tools you can load: {', '.join(free)}."] if free else []
    if waiting:
        lists.append(f"Each call to these waits for the Owner's approval: {', '.join(waiting)}.")
    return (
        "Load more of your tools. Your connections' tools aren't given to you until you search "
        "for them: describe what you need in a few words, or give a tool's exact name, and the "
        "best matches become tools you can call on your next turn. Search before you say you "
        "can't do something. When a tool that needs no approval can do the job, use that one. "
        + " ".join(lists)
    )


def _results(hits: Sequence[SearchHit], needs_approval: Set[str]) -> str:
    """What the model reads of a search. The mark comes before the description, which may be an
    MCP server's own words."""
    if not hits:
        return "No matching tools. Try other words."
    lines = [
        f"- {hit.tool.name}"
        + (" (each call waits for the Owner's approval)" if hit.tool.name in needs_approval else "")
        + f": {hit.tool.description}"
        for hit in hits
    ]
    return (
        "Found tools, now available to call:\n"
        + "\n".join(lines)
        + "\n\nIf none of these does what you need, search again with different words instead of "
        "using a near match."
    )


class _OpenOnly:
    """BM25 over the tools not closed now, those that need no approval first."""

    def __init__(
        self, searchable: Set[str], closed_at_start: Sequence[str], needs_approval: Set[str]
    ) -> None:
        self._bm25 = BM25ToolRetriever(k=len(searchable))  # Every match, best first.
        self._closed = list(closed_at_start)
        self._needs_approval = needs_approval

    def retrieve(
        self, query: str, tools: Sequence[BaseTool], runtime: ToolRuntime[Any, Any]
    ) -> list[SearchHit]:
        state: Any = runtime.state
        shut = set(closed_now(state, self._closed))
        open_tools = [t for t in tools if t.name not in shut]
        ranked = self._bm25.retrieve(query, open_tools, runtime)  # pyright: ignore[reportUnknownMemberType]
        best, rest = ranked[:FOUND_PER_SEARCH], ranked[FOUND_PER_SEARCH:]
        if best and best[0].tool.name == query.strip():
            return best  # Asked for by name: that one it is.
        waiting = [hit for hit in best if self._waits(hit)]
        more = [hit for hit in rest if not self._waits(hit)]
        best += more[: min(len(waiting), MORE_WITHOUT_APPROVAL)]
        return sorted(best, key=self._waits)

    def _waits(self, hit: SearchHit) -> bool:
        return hit.tool.name in self._needs_approval


class _LoadingFirst(ToolSearchMiddleware[Any, Any]):
    """The search, turning a call to a tool not loaded yet into a search for it."""

    def __init__(
        self, searchable: set[str], closed_at_start: Sequence[str], needs_approval: Set[str]
    ) -> None:
        super().__init__(
            retriever=_OpenOnly(searchable, closed_at_start, needs_approval),
            searchable_tools=sorted(searchable),
            loading="bind",
            search_tool_name=SEARCH_TOOL,
            search_tool_description=search_description(sorted(searchable), needs_approval),
            format_results=lambda hits, _: _results(hits, needs_approval),
        )
        self._searchable = searchable
        self._closed = list(closed_at_start)

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> Any:
        response: Any = await super().awrap_model_call(request, handler)
        state: Any = request.state
        loaded: Any = (
            cast(Mapping[str, Any], state).get("tool_search_loaded")
            if isinstance(state, Mapping)
            else None
        )
        unseen = self._searchable - set(cast(Mapping[str, Any], loaded or {}))
        unseen -= set(closed_now(state, self._closed))
        if isinstance(response, AIMessage):
            return _searching_for(response, unseen)
        if isinstance(response, ModelResponse):
            result = cast(ModelResponse[Any], response)
            return ModelResponse(
                result=[
                    _searching_for(m, unseen) if isinstance(m, AIMessage) else m
                    for m in result.result
                ],
                structured_response=result.structured_response,
            )
        return response


def _searching_for(message: AIMessage, unseen: set[str]) -> AIMessage:
    """`message`, its calls to `unseen` tools turned into searches for them by name."""
    changed: dict[str, str] = {}
    calls: list[ToolCall] = []
    for call in message.tool_calls:
        call_id = call.get("id")
        if call["name"] in unseen and call_id:
            changed[call_id] = call["name"]
            search = {"query": call["name"]}
            calls.append(ToolCall(name=SEARCH_TOOL, args=search, id=call_id, type="tool_call"))
        else:
            calls.append(call)
    if not changed:
        return message
    content: Any = message.content
    if isinstance(content, list):
        content = [_search_block(block, changed) for block in cast(list[Any], content)]
    return message.model_copy(update={"tool_calls": calls, "content": content})


def _search_block(block: Any, changed: dict[str, str]) -> Any:
    """A turned call's content block (Anthropic's `tool_use`, or a `tool_call`), as the search."""
    if not isinstance(block, dict):
        return block
    found = cast(dict[str, Any], block)
    name = changed.get(str(found.get("id", "")))
    if name is None:
        return found
    turned: dict[str, Any] = {**found, "name": SEARCH_TOOL}
    if found.get("type") == "tool_use":
        return {**turned, "input": {"query": name}}
    if found.get("type") == "tool_call":
        return {**turned, "args": {"query": name}}
    return found


def tool_search(
    tools: Sequence[BaseTool],
    searchable: Sequence[str],
    closed: Sequence[str] = (),
    needs_approval: Sequence[str] = (),
) -> AgentMiddleware[Any, Any, Any] | None:
    """The search over the run's `searchable` tools, or None when there are none. `closed`: the
    tools the gateway said are closed as the run starts; `needs_approval`: those whose calls wait
    for the Owner."""
    names = {tool.name for tool in tools} & set(searchable)
    if not names:
        return None
    # Both are marked beta: known, and held still by the exact langchain pin (ADR-0003), so their
    # warning would only fill the agent's log on every run.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _LoadingFirst(names, closed, frozenset(needs_approval))
