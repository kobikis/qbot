"""qbot's own MCP client (ADR-0004), in the app: the agent never holds a token or a server's
address. Ported from software-factory's hand-written gateway client (no MCP SDK).

It speaks MCP's Streamable HTTP transport to one server: `initialize`, the
`notifications/initialized` notification, `tools/list` (following its cursor) and `tools/call`,
reading each answer as JSON or as an SSE stream, carrying the session id the server hands out and
the protocol version agreed. It offers no client capabilities (no roots, sampling or
elicitation), so a server has nothing to call back into, and it passes over whatever the server
sends besides the answer it waits for. It never follows a redirect, reads at most
`MAX_ANSWER_BYTES` of an answer, and gives up after the session's time.

What a server answers is untrusted text: a call's result is reduced to its text parts (anything
else is named by its type alone), and a server's error is one short line. An HTTP error's reason
is left out if it holds the connection's credential.
"""

import contextlib
import json
import re
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal, cast

import anyio
import httpx

from qbot.mcp.definitions import MAX_TOOLS, Definition, checked, one_line

PROTOCOL_VERSION = "2025-06-18"
KNOWN_VERSIONS = frozenset({"2025-06-18", "2025-03-26", "2025-11-25"})
CLIENT_INFO = {"name": "qbot", "version": "1.0.0"}
MAX_ANSWER_BYTES = 2_000_000
MAX_PAGES = 20
SESSION_SECONDS = 30.0
# How much of an HTTP error's body is read for its reason.
MAX_ERROR_BYTES = 64_000
REASON_LIMIT = 200

type Refusal = Literal["unreachable", "refused-host", "server-refused", "server-error", "timeout"]

UNREACHABLE = "qbot couldn't reach the MCP server."
TOO_LONG = "The MCP server took too long to answer, so qbot gave up."


class McpFailure(Exception):
    """Why a session with an MCP server stopped, in words for the Owner (never a credential)."""

    def __init__(
        self, refusal: Refusal, words: str, *, offers_oauth: bool = False, said: str = ""
    ) -> None:
        super().__init__(words)
        self.refusal: Refusal = refusal
        self.words = words
        # The server's own words, when `words` quotes them: someone else's text.
        self.said = said
        # The server's refusal named its OAuth metadata (RFC 9728's `resource_metadata`): it
        # takes an OAuth sign-in (qbot#78).
        self.offers_oauth = offers_oauth


@dataclass(frozen=True)
class CallResult:
    """A `tools/call` answer: its text (other parts named by type), whether the tool says it
    failed, and the server's `structuredContent` (for model-free reads only; never the model's)."""

    text: str
    is_error: bool
    structured: Any = None


def _content_text(content: list[Any]) -> str:
    parts: list[str] = []
    for part in content:
        item = cast(dict[str, Any], part) if isinstance(part, dict) else {}
        kind: Any = item.get("type")
        text: Any = item.get("text")
        if kind == "text" and isinstance(text, str):
            parts.append(text)
        else:
            shown = (
                kind if isinstance(kind, str) and re.match(r"^[\x21-\x7e]{1,40}$", kind) else "?"
            )
            parts.append(f"[{shown} content, not shown]")
    return "\n\n".join(parts)


class Session:
    def __init__(self, http: httpx.AsyncClient, url: str, headers: Mapping[str, str]) -> None:
        self._http = http
        self._url = url
        self._credential = dict(headers)
        self._session_id: str | None = None
        self._version: str | None = None
        self._next_id = 1

    def _headers(self) -> dict[str, str]:
        headers = {
            **self._credential,
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "user-agent": "qbot",
        }
        if self._session_id is not None:
            headers["mcp-session-id"] = self._session_id
        if self._version is not None:
            headers["mcp-protocol-version"] = self._version
        return headers

    @asynccontextmanager
    async def _send(self, message: dict[str, Any]) -> AsyncGenerator[httpx.Response]:
        try:
            async with self._http.stream(
                "POST", self._url, content=json.dumps(message), headers=self._headers()
            ) as response:
                status = response.status_code
                reason = "" if status < 400 or status == 401 else await self._reason(response)
                _check_status(status, response.headers.get("www-authenticate", ""), reason)
                yield response
        except httpx.ReadTimeout:
            raise McpFailure("timeout", TOO_LONG) from None
        except httpx.HTTPError as error:
            raise McpFailure("unreachable", _transport_words(error)) from None

    async def _reason(self, response: httpx.Response) -> str:
        """Why the server answered with an HTTP error, as it says itself; "" when it doesn't, or
        when its words hold the credential qbot sent."""
        data = b""
        with contextlib.suppress(httpx.HTTPError):
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > MAX_ERROR_BYTES:
                    return ""
        text = data.decode("utf-8", "replace")
        secrets = [part for value in self._credential.values() for part in value.split()]
        if any(secret in text for secret in secrets if len(secret) >= 8):
            return ""
        return _reason_in(text, response.headers.get("content-type", "").lower())

    async def call(self, method: str, params: dict[str, Any]) -> Any:
        request_id = self._next_id
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        async with self._send(message) as response:
            answer = await _read_answer(response, request_id)
            if method == "initialize":
                given = response.headers.get("mcp-session-id")
                if given is not None and re.match(r"^[\x21-\x7e]{1,200}$", given):
                    self._session_id = given
        error: Any = answer.get("error")
        if isinstance(error, dict):
            said = one_line(str(cast(dict[str, Any], error).get("message", "")), 200)
            raise McpFailure(
                "server-error",
                f"The MCP server answered {method} with an error" + (f": {said}." if said else "."),
                said=said,
            )
        return answer.get("result")

    async def open(self) -> None:
        result: Any = await self.call(
            "initialize",
            {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
        )
        agreed: Any = (
            cast(dict[str, Any], result).get("protocolVersion")
            if isinstance(result, dict)
            else None
        )
        if not isinstance(agreed, str) or agreed not in KNOWN_VERSIONS:
            raise McpFailure(
                "server-error", "The MCP server speaks a version of MCP that qbot doesn't."
            )
        self._version = agreed
        async with self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}) as sent:
            await _drain(sent)

    async def close(self) -> None:
        if self._session_id is None:
            return
        # Ending the session is a courtesy: whatever the server says, the work is done.
        with contextlib.suppress(httpx.HTTPError):
            await self._http.request("DELETE", self._url, headers=self._headers())

    async def list_tools(self) -> list[Definition]:
        tools: list[Definition] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            result: Any = await self.call(
                "tools/list", {} if cursor is None else {"cursor": cursor}
            )
            listed: Any = (
                cast(dict[str, Any], result).get("tools") if isinstance(result, dict) else None
            )
            if not isinstance(listed, list):
                raise McpFailure(
                    "server-error", "The MCP server's tool list wasn't one an MCP server sends."
                )
            for value in cast(list[Any], listed):
                definition = checked(value)
                if definition is not None and all(t.name != definition.name for t in tools):
                    tools.append(definition)
            if len(tools) > MAX_TOOLS:
                raise McpFailure(
                    "server-error", f"The MCP server lists more than {MAX_TOOLS} tools."
                )
            following: Any = cast(dict[str, Any], result).get("nextCursor")
            cursor = following if isinstance(following, str) and following else None
            if cursor is None:
                return tools
        raise McpFailure("server-error", "The MCP server's tool list went on for too many pages.")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallResult:
        result: Any = await self.call("tools/call", {"name": name, "arguments": arguments})
        answer = cast(dict[str, Any], result) if isinstance(result, dict) else {}
        content: Any = answer.get("content")
        if not isinstance(content, list):
            raise McpFailure(
                "server-error",
                "The MCP server's answer to the call wasn't one an MCP server sends.",
            )
        return CallResult(
            text=_content_text(cast(list[Any], content)),
            is_error=answer.get("isError") is True,
            structured=answer.get("structuredContent"),
        )


@asynccontextmanager
async def session(
    http: httpx.AsyncClient,
    url: str,
    headers: Mapping[str, str],
    *,
    seconds: float = SESSION_SECONDS,
) -> AsyncGenerator[Session]:
    """A session with the server at `url`, signed in with `headers`, that ends with the block.
    The whole session must finish within `seconds`."""
    opened = Session(http, url, headers)
    try:
        with anyio.fail_after(seconds):
            await opened.open()
            try:
                yield opened
            finally:
                with anyio.CancelScope(shield=True), anyio.move_on_after(2):
                    await opened.close()
    except TimeoutError:
        raise McpFailure("timeout", TOO_LONG) from None


def _transport_words(error: httpx.HTTPError) -> str:
    from qbot.mcp.net import AddressRefused

    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, AddressRefused):
            return str(cause)
        cause = cause.__cause__ or cause.__context__
    return UNREACHABLE


def _reason_in(text: str, content_type: str) -> str:
    """The reason in an HTTP error's body, on one short line: a JSON error's message (JSON-RPC's,
    Google's, OAuth's, or a tool result's text), or a plain-text body."""
    found: Any = None
    try:
        body: Any = json.loads(text)
    except ValueError:
        found = text if content_type.startswith("text/plain") else None
    else:
        # Google's APIs may wrap the error in a list.
        first: Any = body
        if isinstance(body, list):
            first = next(iter(cast(list[Any], body)), None)
        answer = cast(dict[str, Any], first) if isinstance(first, dict) else {}
        error: Any = answer.get("error")
        result: Any = answer.get("result")
        if isinstance(error, dict):
            found = cast(dict[str, Any], error).get("message")
        elif isinstance(result, dict):
            content: Any = cast(dict[str, Any], result).get("content")
            found = _content_text(cast(list[Any], content)) if isinstance(content, list) else None
        else:
            found = answer.get("error_description") or answer.get("message") or error
    return one_line(found, REASON_LIMIT) if isinstance(found, str) else ""


def _check_status(status: int, challenge: str = "", reason: str = "") -> None:
    said = f" It said: {reason}" if reason else ""
    if status in (401, 403):
        raise McpFailure(
            "server-refused",
            f"The MCP server refused qbot's sign-in.{said}",
            said=reason,
            offers_oauth="resource_metadata=" in challenge.lower(),
        )
    if 300 <= status < 400:
        raise McpFailure(
            "server-error", "The MCP server answered with a redirect, which qbot never follows."
        )
    if not 200 <= status < 300:
        raise McpFailure(
            "server-error",
            f"The MCP server answered with an HTTP error ({status}).{said}",
            said=reason,
        )


async def _drain(response: httpx.Response) -> None:
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_ANSWER_BYTES:
            return


async def _read_answer(response: httpx.Response, request_id: int) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "").lower()
    sse = content_type.startswith("text/event-stream")
    data = b""
    async for chunk in response.aiter_bytes():
        data += chunk
        if len(data) > MAX_ANSWER_BYTES:
            raise McpFailure("server-error", "The MCP server's answer was too large.")
        if sse:
            found = _answer_in_events(data.decode("utf-8", "replace"), request_id, final=False)
            if found is not None:
                return found
    text = data.decode("utf-8", "replace")
    if sse:
        found = _answer_in_events(text, request_id, final=True)
        if found is None:
            raise McpFailure("server-error", "The MCP server's stream ended without an answer.")
        return found
    if not content_type.startswith("application/json"):
        raise McpFailure("server-error", "The MCP server answered with something other than JSON.")
    found = _answer_in(_parse(text), request_id)
    if found is None:
        raise McpFailure("server-error", "The MCP server's answer wasn't JSON-RPC.")
    return found


def _answer_in_events(text: str, request_id: int, *, final: bool) -> dict[str, Any] | None:
    events = text.replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    complete = events if final else events[:-1]  # The last piece may still be arriving.
    for event in complete:
        lines = [
            line[5:].removeprefix(" ") for line in event.split("\n") if line.startswith("data:")
        ]
        if lines:
            found = _answer_in(_parse("\n".join(lines)), request_id)
            if found is not None:
                return found
    return None


def _answer_in(message: Any, request_id: int) -> dict[str, Any] | None:
    """The JSON-RPC response to `request_id` in a message or a batch; notifications and the
    server's own requests are passed over."""
    for one in cast(list[Any], message) if isinstance(message, list) else [message]:
        if not isinstance(one, dict):
            continue
        item = cast(dict[str, Any], one)
        if (
            item.get("id") == request_id
            and "method" not in item
            and ("result" in item or "error" in item)
        ):
            return item
    return None


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None
