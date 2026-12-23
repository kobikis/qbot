"""Private-read closing, as the model sees it (ADR-0004).

The gateway enforces the rule: after a private read it refuses, for the rest of the Task, every
tool that would carry what was read to another operator, whatever the agent does
(`qbot.gateway.private_reads`). This middleware keeps the model's view in step, so an honest
model doesn't keep trying:
- the agent's state holds a **private-read flag** and the **closed tools**, from the gateway's
  answers (each tool message's artifact, `qbot.agent.tools`) and from the start of the run (a
  Conversation that read something private starts closed, qbot#7);
- each model call leaves out the closed tools and says, in the system message, that they are
  closed rather than missing;
- both fields have reducers (or, union), so a read inside a Subagent flows back to its parent
  and parallel Subagents don't conflict. qbot's own Subagent carries this middleware too
  (`qbot.agent.run`), since deepagents' Subagents don't inherit the parent's (ADR-0003).
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Annotated, Any, NotRequired, cast, override

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.types import Command


def _either(left: bool | None, right: bool | None) -> bool:
    return bool(left) or bool(right)


def _union(left: list[str] | None, right: list[str] | None) -> list[str]:
    return sorted({*(left or []), *(right or [])})


class PrivateReadState(AgentState[Any]):
    # The reducer must be the last `Annotated` entry, where LangGraph looks for it.
    private_read: NotRequired[Annotated[bool, _either]]
    closed_tools: NotRequired[Annotated[list[str], _union]]


def closed_now(state: Any, closed_at_start: Sequence[str] = ()) -> list[str]:
    """The tools closed now: those closed as the run started, and those the state holds closed
    since (`qbot.agent.tool_search` leaves them out of its search too)."""
    found: Any = (
        cast(dict[str, Any], state).get("closed_tools") if isinstance(state, Mapping) else None
    )
    return _union(list(closed_at_start), _strings(found))


def closed_note(names: Sequence[str]) -> str:
    """What the model is told while tools are closed."""
    return (
        f"Closed for the rest of this Task: {', '.join(names)}. A safety rule closed them because "
        "this Task has read the Owner's private data, and they could carry it out of qbot. They "
        "aren't missing, so never say they are or that you can't do what they do. Answer "
        "without them, and say in your answer which were skipped."
    )


class PrivateReadMiddleware(AgentMiddleware[PrivateReadState, Any]):
    state_schema = PrivateReadState

    def __init__(self, *, read_before: bool = False, closed: Sequence[str] = ()) -> None:
        """`read_before`: the Task starts as having read something private; `closed`: the tools
        the gateway said are closed as the run starts."""
        super().__init__()
        self._read_before = read_before
        self._closed = list(closed)

    @override
    async def abefore_agent(self, state: PrivateReadState, runtime: Any) -> dict[str, Any] | None:
        if not self._read_before and not self._closed:
            return None
        return {
            "private_read": self._read_before or bool(self._closed),
            "closed_tools": self._closed,
        }

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        closed = closed_now(request.state, self._closed)
        if not closed:
            return await handler(request)
        tools = [tool for tool in request.tools if _name(tool) not in closed]
        note = closed_note(closed)
        system = request.system_message
        blocks: list[Any] = [] if system is None else list(system.content_blocks)
        message = SystemMessage(content_blocks=[*blocks, {"type": "text", "text": f"\n\n{note}"}])
        return await handler(request.override(tools=tools, system_message=message))

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        result = await handler(request)
        reads: Any = result.artifact if isinstance(result, ToolMessage) else None
        if not isinstance(reads, dict):
            return result
        found = cast(dict[str, Any], reads)
        update: dict[str, Any] = {"messages": [result]}
        if found.get("private_read") is True:
            update["private_read"] = True
        closed = _strings(found.get("closed"))
        if closed:
            update["closed_tools"] = closed
        return Command(update=update) if len(update) > 1 else result


def _strings(found: Any) -> list[str] | None:
    return [str(item) for item in cast(list[Any], found)] if isinstance(found, list) else None


def _name(tool: Any) -> str:
    if isinstance(tool, dict):
        return str(tool.get("name", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return str(getattr(tool, "name", ""))
