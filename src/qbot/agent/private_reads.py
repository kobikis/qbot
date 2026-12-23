"""Private-read closing, as the model sees it (ADR-0004).

The gateway enforces the rule: after a private read it refuses, for the rest of the Task, every
tool that would carry what was read to another operator, whatever the agent does
(`qbot.gateway.private_reads`). This middleware keeps the model's view in step, so an honest
model doesn't keep trying:
- the agent's state holds a **private-read flag** and the **closed tools**, from the gateway's
  answers (each tool message's artifact, `qbot.agent.tools`) and from the start of the run (a
  Conversation that read something private starts closed, qbot#7);
- a run's tools and system message stay as they were when it started, so the prompt cache holds
  (qbot#82): each model call leaves out the tools closed **as the run started** and says, in the
  system message, that they are closed rather than missing. A tool that closes **during** the
  run stays in the list, and the note goes into the result of the call that closed it, which
  stays in the thread; a call to it reaches the gateway, which refuses it in words. The run
  after (the next Task of the Conversation, or this one carrying on) starts with it left out;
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
from langchain.agents.middleware.types import PrivateStateAttr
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
    # What was closed as this run started: neither handed to a Subagent nor back from one, so
    # each run keeps its own (qbot#82).
    closed_at_start: NotRequired[Annotated[list[str], PrivateStateAttr]]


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

    def _closed_at_start(self, state: Any) -> list[str]:
        found: Any = (
            cast(dict[str, Any], state).get("closed_at_start")
            if isinstance(state, Mapping)
            else None
        )
        return _union(self._closed, _strings(found))

    @override
    async def abefore_agent(self, state: PrivateReadState, runtime: Any) -> dict[str, Any] | None:
        # A Subagent starts with what its parent closed before handing it the work.
        update: dict[str, Any] = {"closed_at_start": closed_now(state, self._closed)}
        if self._read_before or self._closed:
            update["private_read"] = True
            update["closed_tools"] = self._closed
        return update

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        closed = self._closed_at_start(request.state)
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
        before = set(closed_now(request.state, self._closed))
        result = await handler(request)
        if isinstance(result, Command):
            return _with_note_for(result, before)
        reads: Any = result.artifact
        if not isinstance(reads, dict):
            return result
        found = cast(dict[str, Any], reads)
        closed = _strings(found.get("closed")) or []
        newly = [name for name in closed if name not in before]
        if newly:
            result = _noted(result, newly)
        update: dict[str, Any] = {"messages": [result]}
        if found.get("private_read") is True:
            update["private_read"] = True
        if closed:
            update["closed_tools"] = closed
        return Command(update=update) if len(update) > 1 else result


def _noted(message: ToolMessage, names: Sequence[str]) -> ToolMessage:
    """The tool's answer, then the note on the tools its call closed."""
    note = closed_note(names)
    content: Any = message.content
    if isinstance(content, str):
        return message.model_copy(update={"content": f"{content}\n\n{note}"})
    blocks = [*cast(list[Any], content), {"type": "text", "text": f"\n\n{note}"}]
    return message.model_copy(update={"content": blocks})


def _with_note_for(result: Command[Any], before: set[str]) -> Command[Any]:
    """A Subagent's report (deepagents' `task`), with the note on what its reads closed."""
    update: Any = result.update
    if not isinstance(update, dict):
        return result
    found = cast(dict[str, Any], update)
    newly = [name for name in _strings(found.get("closed_tools")) or [] if name not in before]
    messages: Any = found.get("messages")
    if not newly or not isinstance(messages, list):
        return result
    noted = [
        _noted(m, newly) if isinstance(m, ToolMessage) else m for m in cast(list[Any], messages)
    ]
    return Command(
        graph=result.graph,
        update={**found, "messages": noted},
        resume=result.resume,
        goto=result.goto,
    )


def _strings(found: Any) -> list[str] | None:
    return [str(item) for item in cast(list[Any], found)] if isinstance(found, list) else None


def _name(tool: Any) -> str:
    if isinstance(tool, dict):
        return str(tool.get("name", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return str(getattr(tool, "name", ""))
