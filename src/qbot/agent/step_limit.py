"""A Task's step budget, as the model sees it (qbot#76).

LangGraph stops a run after `recursion_limit` graph steps, with an error and no answer, and one
round of the model calling tools takes several graph steps. So qbot keeps its own, smaller
budget, counted in the model's turns: once this Task's turns reach `MAX_TURNS`, the next call
tells the model to answer now with what it has, and any tool calls in its reply are dropped, so
the run ends with an answer. The graph's limit (`qbot.agent.run.RECURSION_LIMIT`) sits well
above it, as a backstop.

A turn is one of the model's messages since the Owner's last one, so a Task resumed after the
agent stopped, or continued after an approval, carries on counting where it was. qbot's
Subagent carries this middleware too (`qbot.agent.run`), with a budget of its own.

The note is added after the last message, not to the system message, so the prompt cache holds.
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, override

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

# How many turns of the model one Task (or one Subagent's part of it) may take before it must
# answer: above the Browser's 30 page actions, with room for searches and the Plan.
MAX_TURNS = 40

WRAP_UP = (
    "You have used every step this Task may take, so you can't call any more tools. Answer the "
    "Owner now with what you found, with links, and say plainly what you couldn't check."
)


def turns_taken(messages: Sequence[BaseMessage]) -> int:
    """The model's messages since the last of the Owner's."""
    turns = 0
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, AIMessage):
            turns += 1
    return turns


def _answer_only(message: AIMessage) -> AIMessage:
    """The message's text, without its tool calls (or any other block)."""
    content: Any = message.content
    if isinstance(content, str):
        text = content
    else:
        text = "".join(
            block.get("text", "") if isinstance(block, dict) else str(block)  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            for block in content  # pyright: ignore[reportUnknownVariableType]
            if isinstance(block, str) or (isinstance(block, dict) and block.get("type") == "text")  # pyright: ignore[reportUnknownMemberType]
        )
    return AIMessage(
        content=text,
        id=message.id,
        response_metadata=message.response_metadata,
        usage_metadata=message.usage_metadata,
    )


class StepLimitMiddleware(AgentMiddleware[Any, Any]):
    def __init__(self, max_turns: int = MAX_TURNS) -> None:
        super().__init__()
        self._max_turns = max_turns
        # Whether this run reached the budget: `qbot.agent.run` reads it to word a wrap-up that
        # gave no text.
        self.reached = False

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        if turns_taken(request.messages) < self._max_turns:
            return await handler(request)
        self.reached = True
        note = HumanMessage(content=WRAP_UP)
        response = await handler(request.override(messages=[*request.messages, note]))
        result = [
            _answer_only(message) if isinstance(message, AIMessage) else message
            for message in response.result
        ]
        return ModelResponse(result=result, structured_response=response.structured_response)
