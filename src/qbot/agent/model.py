"""The agent's chat model in its container: Claude, through the gateway, which adds the key."""

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel

from qbot.agent.protocol import ANTHROPIC_PATH, GATEWAY_URL, TaskRequest

MAX_TOKENS = 8192


def gateway_model(request: TaskRequest, *, gateway_url: str = GATEWAY_URL) -> BaseChatModel:
    """Claude at the gateway. The "API key" is the Task's gateway key: the gateway swaps it for
    the Owner's real one, which never enters the container."""
    return ChatAnthropic(
        model_name=request.model.name,
        base_url=gateway_url + ANTHROPIC_PATH,
        api_key=request.key,  # pyright: ignore[reportArgumentType]
        max_tokens_to_sample=MAX_TOKENS,
        max_retries=2,
        timeout=None,
        stop=None,
    )
