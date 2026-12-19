"""The Owner's Facts in every Task (qbot#11): qbot's own small middleware, not deepagents'
MemoryMiddleware (ADR-0003).

MemoryMiddleware loads its files into the thread's state once, so on a checkpointed Conversation
an edit never shows (deepagents #6122), and it lets the model write that memory. Here the app
writes the Facts section (`qbot.facts.prompt`); the agent fetches it from the gateway at the start
of every run (`load_facts`) and `FactsMiddleware` adds it to the end of the system prompt on each
model call. Nothing of it goes into the thread's state.
"""

from collections.abc import Awaitable, Callable
from typing import Any, cast, override

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import SystemMessage

from qbot.agent.gateway_client import GatewayClient


async def load_facts(gateway: GatewayClient) -> str:
    """The Facts section as the app wrote it now, or "" when there are none."""
    answer: Any = await gateway.call("/facts", {})
    prompt: Any = cast(dict[str, Any], answer).get("prompt") if isinstance(answer, dict) else None
    return prompt if isinstance(prompt, str) else ""


class FactsMiddleware(AgentMiddleware):
    """Adds `prompt` to the end of the system prompt. Keep it last in the agent's middleware, so
    it comes after every other section."""

    def __init__(self, prompt: str) -> None:
        super().__init__()
        self.prompt = prompt

    def _with_facts(self, request: ModelRequest) -> ModelRequest:
        if not self.prompt:
            return request
        blocks: list[Any] = (
            list(request.system_message.content_blocks) if request.system_message else []
        )
        text = f"\n\n{self.prompt}" if blocks else self.prompt
        blocks.append({"type": "text", "text": text})
        return request.override(system_message=SystemMessage(content_blocks=blocks))

    @override
    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        return handler(self._with_facts(request))

    @override
    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        return await handler(self._with_facts(request))
