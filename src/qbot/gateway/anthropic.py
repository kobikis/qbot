"""The model call: the agent's Anthropic client points at the gateway, which adds the Owner's key
(from the Keychain) and forwards to api.anthropic.com.

Only the Messages API is forwarded (`/v1/messages`, `/v1/messages/count_tokens`), as one JSON
object, for the Task's own model, never with `mcp_servers` (MCP goes through the gateway,
ADR-0004). Only a few headers cross; the agent's key never does. Redirects aren't followed, so the
key can't be carried to another host.
"""

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import httpx

ANTHROPIC = "https://api.anthropic.com"
ANTHROPIC_KEY_SECRET = "anthropic-api-key"  # noqa: S105 (a name, not a value)
FORWARDED_PATHS = frozenset({"/v1/messages", "/v1/messages/count_tokens"})
FORWARDED_REQUEST_HEADERS = ("anthropic-version", "anthropic-beta", "accept")
FORWARDED_RESPONSE_HEADERS = ("content-type", "request-id", "retry-after")
MAX_BODY_BYTES = 32 * 1024 * 1024

NO_KEY = "qbot has no Anthropic API key. Add one named anthropic-api-key in Settings → Secrets."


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


def checked_body(raw: bytes, model: str) -> dict[str, Any]:
    """The request body, if the gateway may forward it."""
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
    if body.get("model") != model:  # pyright: ignore[reportUnknownMemberType]
        raise Refused(403, f"This Task runs on {model} only.")
    return body  # pyright: ignore[reportUnknownVariableType]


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

    async def aclose(self) -> None:
        await self._client.aclose()
