"""The model call: the agent's Anthropic client points at the gateway, which adds the Owner's key
(from the Keychain) and forwards to api.anthropic.com.

It also makes the app's own short calls, on the trusted side, so the key goes to the same one
host: Settings → Model's check (`check_key`: one minimal request with a pasted or saved key, on
the cheapest model) and the routing question before an Owner's Task (`brief_answer`,
`qbot.model.task`).

Only the Messages API is forwarded (`/v1/messages`, `/v1/messages/count_tokens`), as one JSON
object, for the Task's own model or its Subagents' (ADR-0006), never with `mcp_servers` (MCP goes
through the gateway, ADR-0004). Only a few headers cross; the agent's key never does. Redirects
aren't followed, so the key can't be carried to another host.

Each forwarded call also asks Claude to drop, not refuse, an earlier thinking block whose prefix
changed (`with_thinking_binding`). qbot isn't append-only yet: each Task's system prompt says the
time, and a private read takes closed tools out of the next call (ADR-0004). Either one changes
what came before the thinking Claude did earlier, and the models with preserved thinking then
answer 400 "bound to a different conversation". Until qbot keeps a Conversation's system prompt
and tools as they were (qbot#47), the stale thinking is dropped instead.
"""

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlsplit

import httpx

from qbot.gateway.usage import Usage, claude_usage

ANTHROPIC = "https://api.anthropic.com"
ANTHROPIC_KEY_SECRET = "anthropic-api-key"  # noqa: S105 (a name, not a value)
FORWARDED_PATHS = frozenset({"/v1/messages", "/v1/messages/count_tokens"})
FORWARDED_REQUEST_HEADERS = ("anthropic-version", "anthropic-beta", "accept")
FORWARDED_RESPONSE_HEADERS = ("content-type", "request-id", "retry-after")
MAX_BODY_BYTES = 32 * 1024 * 1024
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"

NO_KEY = "qbot has no Anthropic API key. Paste one in Settings → Model."


@dataclass(frozen=True)
class KeyCheck:
    """Whether Claude took a key, in words for the Owner. Never holds the key."""

    works: bool
    message: str


def _error_field(response: httpx.Response, name: str) -> str:
    """A field of the API's error object ({"error": {"type", "message"}}), or ""."""
    try:
        body: Any = response.json()
    except ValueError:
        return ""
    error: Any = cast(dict[str, Any], body).get("error") if isinstance(body, dict) else None
    value: Any = cast(dict[str, Any], error).get(name) if isinstance(error, dict) else None
    return value if isinstance(value, str) else ""


def _scrubbed(text: str, api_key: str) -> str:
    return " ".join(text.replace(api_key, "[the API key]").split())[:200]


def key_check_words(response: httpx.Response, api_key: str) -> KeyCheck:
    """What Claude's answer to the check means. Ported from software-factory's
    claude-credential-check.ts. The words never repeat the key."""
    status = response.status_code
    said = _scrubbed(_error_field(response, "message"), api_key)
    if response.is_success:
        return KeyCheck(True, "Claude took the API key.")
    if status == 429:
        return KeyCheck(True, "Claude took the API key, but is rate-limiting it right now.")
    if status == 401:
        return KeyCheck(
            False,
            "Claude refused the API key: it's wrong or revoked. Make a new one in the Claude "
            "Console.",
        )
    if status == 403:
        return KeyCheck(
            False,
            "Claude knows the API key but won't let it make requests. Check its workspace and "
            "billing in the Claude Console.",
        )
    if (
        status == 402
        or _error_field(response, "type") == "billing_error"
        or "credit balance" in said.lower()
    ):
        return KeyCheck(False, f"Claude says the credit ran out: {said}")
    if status >= 500:
        return KeyCheck(
            False, f"Claude couldn't answer the check ({status}). Try again in a minute."
        )
    return KeyCheck(False, f"Claude answered the check with an error ({status}): {said}")


@dataclass(frozen=True)
class BriefAnswer:
    """What a short call answered, and what it used."""

    text: str
    usage: Usage


class Refused(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _upstream_base(base: str) -> str:
    """api.anthropic.com, or a test-only fake on this machine's loopback (plain http), so the
    Owner's key can't be sent anywhere else."""
    if base.rstrip("/") == ANTHROPIC:
        return ANTHROPIC
    parts = urlsplit(base)
    if parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}:
        return base.rstrip("/")
    raise ValueError("The gateway sends model calls to api.anthropic.com or a loopback fake only.")


def checked_body(raw: bytes, models: Sequence[str]) -> dict[str, Any]:
    """The request body, if the gateway may forward it: a call for one of the Task's `models`."""
    if len(raw) > MAX_BODY_BYTES:
        raise Refused(413, "That model call is too large.")
    try:
        body: Any = json.loads(raw)
    except ValueError:
        raise Refused(400, "A model call is one JSON object.") from None
    if not isinstance(body, dict):
        raise Refused(400, "A model call is one JSON object.")
    if "mcp_servers" in body:
        raise Refused(403, "MCP servers are reached through the gateway, not the model call.")
    if body.get("model") not in models:  # pyright: ignore[reportUnknownMemberType]
        raise Refused(403, f"This Task runs on {' and '.join(models)} only.")
    return body  # pyright: ignore[reportUnknownVariableType]


def with_thinking_binding(
    body: dict[str, Any], beta: str | None
) -> tuple[dict[str, Any], str | None]:
    """The body and `anthropic-beta` header to forward: thinking that failed the prefix check is
    dropped (`block_binding.prefix_mismatch_behavior: "drop_block"`, which needs the beta), not
    refused with a 400. Adaptive thinking is what these models do anyway; a call with thinking
    off is left as it is, since the setting is refused there."""
    thinking: Any = body.get("thinking")
    if thinking is None:
        thinking = {"type": "adaptive"}
    if not isinstance(thinking, dict) or cast(dict[str, Any], thinking).get("type") != "adaptive":
        return body, beta
    binding = {"prefix_mismatch_behavior": "drop_block"}
    updated = {**body, "thinking": {**cast(dict[str, Any], thinking), "block_binding": binding}}
    betas = [b.strip() for b in (beta or "").split(",") if b.strip()]
    if THINKING_BINDING_BETA not in betas:
        betas.append(THINKING_BINDING_BETA)
    return updated, ",".join(betas)


class AnthropicUpstream:
    def __init__(
        self, base: str = ANTHROPIC, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.base = _upstream_base(base)
        self._client = httpx.AsyncClient(
            base_url=self.base,
            transport=transport,
            timeout=httpx.Timeout(600.0, connect=10.0),
            follow_redirects=False,
        )

    async def forward(
        self, path: str, query: str, headers: dict[str, str], body: dict[str, Any], api_key: str
    ) -> tuple[int, dict[str, str], AsyncIterator[bytes]]:
        if path not in FORWARDED_PATHS:
            raise Refused(404, "The gateway forwards Anthropic's Messages API only.")
        out = {name: headers[name] for name in FORWARDED_REQUEST_HEADERS if name in headers}
        body, beta = with_thinking_binding(body, out.get("anthropic-beta"))
        if beta is not None:
            out["anthropic-beta"] = beta
        out["content-type"] = "application/json"
        out["x-api-key"] = api_key
        request = self._client.build_request(
            "POST",
            path,
            params={"beta": "true"} if query == "beta=true" else None,
            headers=out,
            content=json.dumps(body).encode(),
        )
        response = await self._client.send(request, stream=True)
        kept = {
            name: response.headers[name]
            for name in FORWARDED_RESPONSE_HEADERS
            if name in response.headers
        }

        async def chunks() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()

        return response.status_code, kept, chunks()

    async def check_key(self, api_key: str, model: str) -> KeyCheck:
        """One minimal request with `api_key` (one word in, one token back, on `model`): whether
        Claude takes it. The key goes only into this request's header."""
        try:
            response = await self._client.post(
                "/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                content=json.dumps(
                    {
                        "model": model,
                        "max_tokens": 1,
                        "messages": [{"role": "user", "content": "Hi"}],
                    }
                ).encode(),
                timeout=30.0,
            )
        except httpx.HTTPError as error:
            cause = _scrubbed(str(error) or type(error).__name__, api_key)
            return KeyCheck(False, f"Couldn't reach Claude: {cause}")
        return key_check_words(response, api_key)

    async def brief_answer(
        self, api_key: str, model: str, *, system: str, text: str, max_tokens: int
    ) -> BriefAnswer | None:
        """One short question from the app (no tools, no history) on `model`; None if Claude
        couldn't answer it. The key goes only into this request's header."""
        try:
            response = await self._client.post(
                "/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                content=json.dumps(
                    {
                        "model": model,
                        "max_tokens": max_tokens,
                        "system": system,
                        "messages": [{"role": "user", "content": text}],
                    }
                ).encode(),
                timeout=30.0,
            )
        except httpx.HTTPError:
            return None
        if not response.is_success:
            return None
        try:
            body: Any = response.json()
        except ValueError:
            return None
        content: Any = cast(dict[str, Any], body).get("content") if isinstance(body, dict) else None
        blocks = cast(list[Any], content) if isinstance(content, list) else []
        words = "".join(
            str(cast(dict[str, Any], block).get("text", ""))
            for block in blocks
            if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "text"
        )
        return BriefAnswer(text=words, usage=claude_usage(response.content, model))

    async def aclose(self) -> None:
        await self._client.aclose()
