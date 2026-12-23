"""A fake chat model for Proposals: it calls a tool, then answers from what came of it.

It decides from the conversation, not from a script position, so it behaves the same when the
paused thread resumes in a new run (as after Approve, or after a restart): with no tool result
yet it makes `calls`; once a tool result is back it answers "Approved: …" or "Rejected: …".
Only this turn counts (the messages after the Owner's last one): a Conversation's thread also
holds its earlier Tasks' tool results.
"""

from collections.abc import Sequence
from typing import Any, override

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field

from qbot.agent.private_reads import closed_note
from qbot.agent.protocol import TaskRequest
from qbot.agent.tool_search import SEARCH_TOOL

CLOSED = closed_note([]).split(":")[0]


class ProposingChatModel(BaseChatModel):
    calls: list[dict[str, Any]]
    # Calls made first, in a step of their own (reading a page, say), before `calls`.
    before: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])

    @property
    @override
    def _llm_type(self) -> str:
        return "proposing-fake"

    @override
    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        return self

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        asked = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
        turn = messages[asked + 1 :]
        steps = [i for i, m in enumerate(turn) if isinstance(m, AIMessage) and m.tool_calls]
        results = [m for m in turn[steps[-1] + 1 :] if isinstance(m, ToolMessage)] if steps else []
        if not results and not steps:
            message = AIMessage(content="", tool_calls=self.before or self.calls)  # pyright: ignore[reportArgumentType]
        elif self.before and len(steps) == 1 and results:
            message = AIMessage(content="", tool_calls=self.calls)  # pyright: ignore[reportArgumentType]
        else:
            words = "; ".join(
                f"{'Rejected' if m.status == 'error' else 'Approved'}: {_answer(m)}"
                for m in results
            )
            message = AIMessage(content=words)
        return ChatResult(generations=[ChatGeneration(message=message)])


def _answer(message: ToolMessage) -> str:
    """The tool's answer, without the note on what its call closed (`qbot.agent.private_reads`)."""
    return message.text.split(f"\n\n{CLOSED}")[0]


def searching(name: str, call_id: str = "search-1") -> dict[str, Any]:
    """A `tool_search` for `name`: what a model does before calling a connection's tool, which
    it isn't given until it searches (`qbot.agent.tool_search`)."""
    return {"name": SEARCH_TOOL, "args": {"query": name}, "id": call_id}


def send_call(
    call_id: str = "call-1", to: str = "Dana", text: str = "Running late."
) -> dict[str, Any]:
    return {"name": "send_message", "args": {"to": to, "text": text}, "id": call_id}


def reply_call(
    call_id: str = "call-r", to: str = "Dana", text: str = "Running late, start without me."
) -> dict[str, Any]:
    """A call to `draft_reply` (`support.approval_area.demo_reply`): an editable Proposal."""
    return {"name": "draft_reply", "args": {"to": to, "text": text}, "id": call_id}


def proposing(*calls: dict[str, Any], before: Sequence[dict[str, Any]] = ()):
    """A model factory: each run gets a fresh model that makes `calls` (one send by default),
    after `before` in a step of their own."""

    def model(_: TaskRequest) -> BaseChatModel:
        return ProposingChatModel(calls=list(calls) or [send_call()], before=list(before))

    return model
