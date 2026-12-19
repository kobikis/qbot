"""Files the Owner attached to a Task's message: they reach that Task only.

The message the agent keeps (and the Conversation's checkpoints save) names each file. Each
image's bytes are added to that message for every model call of this Task, by middleware, and so
never enter the saved state: a later Task of the Conversation knows the files' names, not their
contents. Audio and video reach the model by name only.
"""

from collections.abc import Awaitable, Callable
from typing import Any, override

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage

from qbot.agent.protocol import MessageFile, TaskRequest


def _line(file: MessageFile, number: int) -> str:
    if file.kind == "audio":
        return f"- {file.name} (audio, which you can't hear: only its name)"
    if file.kind == "video":
        return f"- {file.name} (video, which you can't watch: only its name)"
    return f"- {file.name} (image {number}, below)"


def message_id(request: TaskRequest) -> str:
    return f"task-{request.task_id}"


def human_message(request: TaskRequest) -> HumanMessage:
    """The Task's message as the agent keeps it: its text, then the names of its files."""
    if not request.files:
        return HumanMessage(content=request.text, id=message_id(request))
    lines: list[str] = []
    images = 0
    for file in request.files:
        images += file.kind == "image"
        lines.append(_line(file, images))
    text = f"{request.text}\n\nAttached to this message:\n" + "\n".join(lines)
    return HumanMessage(content=[{"type": "text", "text": text}], id=message_id(request))


class MessageFilesMiddleware(AgentMiddleware[Any, Any]):
    """Adds the Task's images to its message on each model call, leaving the state as it is."""

    def __init__(self, request: TaskRequest) -> None:
        super().__init__()
        self._id = message_id(request)
        self._images: list[dict[str, Any]] = [
            {"type": "image", "base64": f.base64, "mime_type": f.mime_type}
            for f in request.files
            if f.kind == "image" and f.base64
        ]

    def _with_images(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        if not self._images:
            return request
        messages: list[Any] = []
        for message in request.messages:
            if isinstance(message, HumanMessage) and message.id == self._id:
                content: Any = message.content
                blocks: list[Any] = (
                    [{"type": "text", "text": content}] if isinstance(content, str) else [*content]
                )
                message = message.model_copy(update={"content": [*blocks, *self._images]})
            messages.append(message)
        return request.override(messages=messages)

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        return await handler(self._with_images(request))
