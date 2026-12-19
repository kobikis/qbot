"""Stand-ins for the agent in the app's tests."""

import asyncio
import threading
from collections.abc import AsyncIterator, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult

from qbot.agent.fake_model import ScriptedChatModel
from qbot.agent.protocol import TaskRequest
from qbot.tasks.runner import AgentUnavailable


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


class _Talking(ScriptedChatModel):
    models: Any
    text: str

    async def _agenerate(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> ChatResult:
        self.models.seen.append((self.text, list(messages)))
        gate: threading.Event | None = self.models.gates.get(self.text)
        while gate is not None and not gate.is_set():
            await asyncio.sleep(0.01)
        return await super()._agenerate(messages, *args, **kwargs)


class TalkingModels:
    """A model factory for the in-process agent: each Task's model answers "Answer to <text>".
    It remembers what every model call was sent, and `hold(text)` keeps that Task working until
    the returned event is set."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, list[BaseMessage]]] = []
        self.gates: dict[str, threading.Event] = {}

    def hold(self, text: str) -> threading.Event:
        return self.gates.setdefault(text, threading.Event())

    def sent(self, text: str) -> list[str]:
        """What the model was sent for the Task asking `text`, as plain strings."""
        return [str(m.content) for t, messages in self.seen if t == text for m in messages]

    def __call__(self, request: TaskRequest) -> BaseChatModel:
        return _Talking(
            messages=iter([f"Answer to {request.text}"]), models=self, text=request.text
        )
