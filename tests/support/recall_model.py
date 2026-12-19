"""A fake model that recalls Notes: asked "recall notes: <words>", it calls search_notes for the
words, then answers with what the tool gave it, saying how many images it saw. So a test (and the
e2e app) can show a Note reaching the model, images included, with no real model."""

import re
from collections.abc import Callable
from typing import Any, override

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.protocol import TaskRequest

CUE = re.compile(r"^recall notes:\s*(.+)$", re.IGNORECASE | re.DOTALL)


def _blocks(content: Any) -> list[Any]:
    return [content] if isinstance(content, str) else list(content)


class RecallNotesModel(BaseChatModel):
    @override
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    @property
    @override
    def _llm_type(self) -> str:
        return "recall-notes-fake"

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        results = [m for m in messages if isinstance(m, ToolMessage)]
        if not results:
            question = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
            match = CUE.match(str(question.text).strip())
            words = match.group(1).strip() if match else str(question.text)
            reply = AIMessage(
                content="",
                tool_calls=[{"name": "search_notes", "args": {"query": words}, "id": "recall-1"}],
            )
        else:
            blocks = _blocks(results[-1].content)
            texts = [b if isinstance(b, str) else str(b.get("text", "")) for b in blocks]
            images = [b for b in blocks if isinstance(b, dict) and b.get("type") == "image"]  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            count = len(images)  # pyright: ignore[reportUnknownArgumentType]
            seen = "1 image" if count == 1 else f"{count} images"
            reply = AIMessage(
                content=f"From your Notes ({seen} seen):\n\n" + "\n".join(t for t in texts if t)
            )
        return ChatResult(generations=[ChatGeneration(message=reply)])


def recall_or(
    other: Callable[[TaskRequest], BaseChatModel],
) -> Callable[[TaskRequest], BaseChatModel]:
    """The recall model for a "recall notes: …" request, `other` for anything else."""

    def model(request: TaskRequest) -> BaseChatModel:
        return RecallNotesModel() if CUE.match(request.text.strip()) else other(request)

    return model
