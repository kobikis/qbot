"""Stand-ins for the agent in the app's tests."""

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, override

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.fake_model import ScriptedChatModel
from qbot.agent.protocol import TaskRequest
from qbot.gateway import Gateway
from qbot.tasks.runner import AgentUnavailable, InProcessAgentRunner


class LinesRunner:
    """An agent that writes these lines (well-formed or not), and remembers each request."""

    def __init__(self, lines: Sequence[str] = (), *, unavailable: str | None = None) -> None:
        self.lines = list(lines)
        self.unavailable = unavailable
        self.requests: list[TaskRequest] = []

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        if self.unavailable is not None:
            raise AgentUnavailable(self.unavailable)
        for line in self.lines:
            yield line


class Script:
    """A scripted model that every run of a Task shares, so a resumed run carries on with the next
    message. It remembers what it was sent each call, and at the calls in `die_at` (counted from
    1, across runs) the agent dies there: it stops writing, as a killed container does."""

    def __init__(
        self,
        *messages: AIMessage | str,
        die_at: Sequence[int] = (),
        reply: Callable[[list[BaseMessage]], str] | None = None,
    ) -> None:
        """Plays `messages` back in turn, or answers each call with `reply(what it was sent)`."""
        self.messages = list(messages)
        self.reply = reply
        self.die_at = set(die_at)
        self.calls = 0
        self.seen: list[list[BaseMessage]] = []
        self.dead = asyncio.Event()

    async def turn(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls += 1
        self.seen.append(list(messages))
        if self.calls in self.die_at:
            self.dead.set()
            await asyncio.Event().wait()  # Hangs until the run is torn down.
        message = self.reply(messages) if self.reply is not None else self.messages.pop(0)
        return message if isinstance(message, AIMessage) else AIMessage(content=message)


class _ScriptTurn(ScriptedChatModel):
    script: Any = None

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=await self.script.turn(messages))])


class DyingAgent:
    """The real agent in-process on a `Script`, through the real gateway, which can be killed
    mid-Task (`Script.die_at`) or be unable to start (`down`, as when Docker isn't running): then
    `prepare` and `run` raise `AgentUnavailable(down)`, as `DockerAgentRunner` does."""

    def __init__(self, gateway: Gateway, script: Script) -> None:
        self.gateway = gateway
        self.script = script
        self.down: str | None = None
        self.requests: list[TaskRequest] = []

    async def prepare(self) -> None:
        if self.down is not None:
            raise AgentUnavailable(self.down)

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        await self.prepare()
        self.requests.append(request)
        self.script.dead = dead = asyncio.Event()
        model = _ScriptTurn(messages=iter([]), script=self.script)
        lines = aiter(InProcessAgentRunner(self.gateway, lambda _: model).run(request))
        line: asyncio.Future[str] | None = None
        try:
            while True:
                line = asyncio.ensure_future(anext(lines))
                died = asyncio.ensure_future(dead.wait())
                await asyncio.wait({line, died}, return_when=asyncio.FIRST_COMPLETED)
                died.cancel()
                if not line.done():
                    return
                try:
                    yield line.result()
                except StopAsyncIteration:
                    return
        finally:
            # Tear the agent down, as `docker kill` would.
            if line is not None and not line.done():
                line.cancel()
                await asyncio.gather(line, return_exceptions=True)
            await lines.aclose()  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
