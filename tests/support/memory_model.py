"""A fake model that recalls Memory: asked "recall memory: <words>", it calls `recall` for the
words, then answers "From memory:" and what the tool gave it. So a test (and the e2e app) can show
an earlier Task reaching the model, with no real model."""

import re
from collections.abc import Callable
from typing import Any, override

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.protocol import TaskRequest

CUE = re.compile(r"^recall memory:\s*(.+)$", re.IGNORECASE | re.DOTALL)


def _text(content: Any) -> str:
    blocks = [content] if isinstance(content, str) else list(content)
    return "\n".join(b if isinstance(b, str) else str(b.get("text", "")) for b in blocks)


class RecallMemoryModel(BaseChatModel):
    @override
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    @property
    @override
    def _llm_type(self) -> str:
        return "recall-memory-fake"

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        # Only what came after the Owner's last message: a Conversation holds earlier turns.
        last = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        results = [m for m in messages[last:] if isinstance(m, ToolMessage)]
        if not results:
            match = CUE.match(str(messages[last].text).strip())
            words = match.group(1).strip() if match else str(messages[last].text)
            reply = AIMessage(
                content="",
                tool_calls=[{"name": "recall", "args": {"query": words}, "id": "memory-1"}],
            )
        else:
            reply = AIMessage(content="From memory:\n\n" + _text(results[-1].content))
        return ChatResult(generations=[ChatGeneration(message=reply)])


def recall_memory_or(
    other: Callable[[TaskRequest], BaseChatModel],
) -> Callable[[TaskRequest], BaseChatModel]:
    """The recall model for a "recall memory: …" request, `other` for anything else."""

    def model(request: TaskRequest) -> BaseChatModel:
        return RecallMemoryModel() if CUE.match(request.text.strip()) else other(request)

    return model
