"""Tools the model finds when it needs them (qbot#80, ADR-0003 amendment).

Every tool the model is given is sent, whole, on each model call, and an MCP connection may
have a hundred. So a tool the gateway marks `searchable` (an MCP connection's On and Ask tools,
`qbot.mcp.tools`) isn't given up front. The model calls `tool_search` with a few words, and the
best matches become ordinary tools for the rest of the Conversation: LangChain's
ToolSearchMiddleware, searching on the client (BM25 over names and descriptions), so it works on
every model qbot runs on. Its description names every searchable tool, so the model knows what
there is and can search by name.

The search never finds a tool closed after a private read (ADR-0004): the catalog leaves out
what `qbot.agent.private_reads` holds closed, and PrivateReadMiddleware still takes a closed
tool out of a model call that was given it before it closed. The gateway refuses a closed call
whatever the agent does, and runs only the tools it lists.

qbot's Subagent carries a search of its own (`qbot.agent.run`), over the same tools.
"""

import warnings
from collections.abc import Mapping, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware, BM25ToolRetriever, ToolSearchMiddleware
from langchain_core.tools import BaseTool

from qbot.agent.private_reads import closed_now

SEARCH_TOOL = "tool_search"
# How many tools one search loads: each stays loaded for the rest of the Conversation.
FOUND_PER_SEARCH = 5


def search_description(names: Sequence[str]) -> str:
    """What the model reads about `tool_search`: how to use it, and every tool it can find."""
    return (
        "Load more of your tools. Your connections' tools aren't given to you until you search "
        "for them: describe what you need in a few words, or give a tool's exact name, and the "
        f"best {FOUND_PER_SEARCH} matches become tools you can call on your next turn. Search "
        "before you say you can't do something. The tools you can load: "
        + ", ".join(sorted(names))
        + "."
    )


def tool_search(
    tools: Sequence[BaseTool], searchable: Sequence[str], closed: Sequence[str] = ()
) -> AgentMiddleware[Any, Any, Any] | None:
    """The search over the run's `searchable` tools, or None when there are none. `closed`: the
    tools the gateway said are closed as the run starts."""
    names = set(searchable)
    catalog = [tool for tool in tools if tool.name in names]
    if not catalog:
        return None

    def open_tools(state: Mapping[str, Any], _runtime: Any) -> list[BaseTool]:
        shut = set(closed_now(state, closed))
        return [tool for tool in catalog if tool.name not in shut]

    # Both are marked beta: known, and held still by the exact langchain pin (ADR-0003), so their
    # warning would only fill the agent's log on every run.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ToolSearchMiddleware(
            retriever=BM25ToolRetriever(k=FOUND_PER_SEARCH),
            searchable_tools=open_tools,
            loading="bind",
            search_tool_name=SEARCH_TOOL,
            search_tool_description=search_description([tool.name for tool in catalog]),
        )
