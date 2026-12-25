"""The agent's chat model in its container: Claude or Ollama, always through the gateway, which
adds the key (Claude) or reaches Ollama on the Mac (Ollama). The "API key" each client sends is
the Task's gateway key; the Owner's real one never enters the container.

On Ollama, `num_ctx` is the context size the app found for the model, and the model's profile says
it too (less the room kept for the answer), so deepagents summarises the conversation before it
outgrows the context: deepagents can't learn the size from Ollama itself.

`anthropic_client` and `ollama_transport` are for running in-process (tests, `make dev`): they
reach the gateway's app with no socket. In the container both are left out.
"""

from typing import Any

import httpx
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_ollama import ChatOllama

from qbot.agent.protocol import ANTHROPIC_PATH, GATEWAY_URL, OLLAMA_PATH, TaskRequest

MAX_TOKENS = 8192
# When the app sent no context size for a local model.
DEFAULT_OLLAMA_CONTEXT = 8192


def ollama_limits(context_tokens: int | None) -> tuple[int, int, int]:
    """(num_ctx, the most tokens of one answer, the most tokens of input): a quarter of the
    context is kept for the answer."""
    num_ctx = context_tokens or DEFAULT_OLLAMA_CONTEXT
    num_predict = num_ctx // 4
    return num_ctx, num_predict, num_ctx - num_predict


def gateway_model(
    request: TaskRequest,
    *,
    gateway_url: str = GATEWAY_URL,
    anthropic_client: Any = None,
    ollama_transport: httpx.AsyncBaseTransport | None = None,
) -> BaseChatModel:
    if request.model.provider == "ollama":
        num_ctx, num_predict, max_input = ollama_limits(request.model.context_tokens)
        client_kwargs: dict[str, Any] = {
            "headers": {"authorization": f"Bearer {request.key}"},
            "follow_redirects": False,
        }
        async_kwargs: dict[str, Any] = (
            {} if ollama_transport is None else {"transport": ollama_transport}
        )
        return ChatOllama(
            model=request.model.name,
            base_url=gateway_url + OLLAMA_PATH,
            num_ctx=num_ctx,
            num_predict=num_predict,
            client_kwargs=client_kwargs,
            async_client_kwargs=async_kwargs,
            profile={"max_input_tokens": max_input, "max_output_tokens": num_predict},
        )
    return ChatAnthropic(
        model_name=request.model.name,
        base_url=gateway_url + ANTHROPIC_PATH,
        api_key=request.key,  # pyright: ignore[reportArgumentType]
        max_tokens_to_sample=MAX_TOKENS,
        max_retries=2,
        effort=request.model.effort,
        timeout=None,
        stop=None,
        http_async_client=anthropic_client,
    )
