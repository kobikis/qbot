"""Ollama on this Mac, as the app reaches it: its model list, a model's details, a tiny prompt
(Settings → Model's check), and the chat calls the gateway forwards for a Task.

It only ever talks to an address `catalog.ollama_base` accepted (loopback, plain http), never
follows a redirect, and never offers one of Ollama's cloud models. Tests pass a transport to a
fake Ollama. Ported from software-factory's `ollama-check.ts`.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, cast

import httpx

from qbot.model.catalog import is_cloud_model, ollama_context, ollama_model_problem

LIST_TIMEOUT = 5.0
# A model may have to load before it answers.
PROMPT_TIMEOUT = 90.0
CHECK_PROMPT = "Reply with the word OK."
MAX_DETAILS_BYTES = 4 * 1024 * 1024


class OllamaUnreachable(Exception):
    """Ollama didn't answer at the address. The message is the Owner's words."""

    def __init__(self, base: str) -> None:
        super().__init__(
            f"Ollama isn't answering at {base}. Start it (`ollama serve`), or check the address."
        )


@dataclass(frozen=True)
class OllamaCheck:
    models: list[str]
    message: str


@dataclass(frozen=True)
class ModelDetails:
    tools: bool
    context_length: int | None
    remote: bool

    @property
    def context_tokens(self) -> int:
        return ollama_context(self.context_length)


def _models_words(models: list[str]) -> str:
    if len(models) == 1:
        return f"Ollama has 1 model on this Mac: {models[0]}."
    return f"Ollama has {len(models)} models on this Mac: {', '.join(models)}."


def _details(body: Any) -> ModelDetails:
    data = cast(dict[str, Any], body) if isinstance(body, dict) else {}
    capabilities: Any = data.get("capabilities")
    info: Any = data.get("model_info")
    length: int | None = None
    if isinstance(info, dict):
        for key, value in cast(dict[str, Any], info).items():
            if key.endswith(".context_length") and isinstance(value, int):
                length = value
    return ModelDetails(
        tools=isinstance(capabilities, list) and "tools" in capabilities,
        context_length=length,
        remote="remote_host" in data,
    )


class Ollama:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(PROMPT_TIMEOUT, connect=LIST_TIMEOUT),
            follow_redirects=False,
        )

    async def models(self, base: str) -> list[str]:
        """The models Ollama runs on this Mac: no cloud model, no odd name."""
        try:
            response = await self._client.get(f"{base}/api/tags", timeout=LIST_TIMEOUT)
            listed: Any = response.json().get("models") if response.is_success else None
        except httpx.HTTPError, ValueError, AttributeError:
            raise OllamaUnreachable(base) from None
        if not isinstance(listed, list):
            raise OllamaUnreachable(base)
        names: list[str] = []
        for item in cast(list[Any], listed):
            if not isinstance(item, dict):
                continue
            entry = cast(dict[str, Any], item)
            name: Any = entry.get("name")
            if (
                isinstance(name, str)
                and "remote_host" not in entry
                and not is_cloud_model(name)
                and ollama_model_problem(name) is None
            ):
                names.append(name)
        return names

    async def details(self, base: str, model: str) -> ModelDetails | None:
        """What Ollama says of `model`: None if it doesn't have it."""
        try:
            response = await self._client.post(
                f"{base}/api/show", json={"model": model}, timeout=LIST_TIMEOUT
            )
        except httpx.HTTPError:
            raise OllamaUnreachable(base) from None
        if response.status_code == 404:
            return None
        if not response.is_success or len(response.content) > MAX_DETAILS_BYTES:
            raise OllamaUnreachable(base)
        try:
            return _details(response.json())
        except ValueError:
            raise OllamaUnreachable(base) from None

    async def check(self, base: str, model: str | None) -> OllamaCheck:
        """Lists the models, and tries `model` with one tiny prompt: locally and free."""
        models = await self.models(base)
        if not models:
            return OllamaCheck(
                models,
                "Ollama is running, but has no models that run on this Mac. Pull one with "
                "`ollama pull qwen3:8b`, then check again.",
            )
        listed = _models_words(models)
        if model is None:
            return OllamaCheck(models, f"{listed} Pick one, then check again to try it.")
        if model not in models:
            return OllamaCheck(
                models,
                f"{listed} It doesn't have {model}: pull it with `ollama pull {model}`, or pick "
                "another.",
            )
        details = await self.details(base, model)
        try:
            answer = await self._client.post(
                f"{base}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": CHECK_PROMPT}],
                    "stream": False,
                    "options": {"num_predict": 8},
                },
            )
        except httpx.TimeoutException:
            return OllamaCheck(models, f"{listed} {model} didn't answer a tiny prompt in time.")
        except httpx.HTTPError:
            raise OllamaUnreachable(base) from None
        if not answer.is_success:
            return OllamaCheck(
                models,
                f"{listed} {model} didn't answer a tiny prompt (Ollama said {answer.status_code}).",
            )
        if details is not None and details.tools:
            tools = (
                f"It can use tools, and it reads up to {details.context_tokens:,} tokens at a time."
            )
        else:
            tools = "It can't use tools, which qbot's Tasks need: pick a model that can."
        return OllamaCheck(
            models, f"{listed} {model} answered a tiny prompt, locally and free. {tools}"
        )

    async def chat(
        self, base: str, body: bytes
    ) -> tuple[int, dict[str, str], AsyncIterator[bytes]]:
        """Forwards one chat call (the gateway's), streaming Ollama's answer back."""
        request = self._client.build_request(
            "POST",
            f"{base}/api/chat",
            content=body,
            headers={"content-type": "application/json", "accept": "application/json"},
            timeout=httpx.Timeout(600.0, connect=LIST_TIMEOUT),
        )
        try:
            response = await self._client.send(request, stream=True)
        except httpx.HTTPError:
            raise OllamaUnreachable(base) from None
        headers = {"content-type": response.headers.get("content-type", "application/json")}

        async def chunks() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()

        return response.status_code, headers, chunks()

    async def aclose(self) -> None:
        await self._client.aclose()
