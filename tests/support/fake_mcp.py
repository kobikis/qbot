"""A fake MCP server with its own OAuth authorization server, for tests and the e2e app. Never a
real one (CLAUDE.md: default tests use fakes only).

One `FakeMcp` serves every host name it is reached at (from the Host header, or the first path
segment under `/fake-mcp/` when a browser comes to its consent page in e2e):
- `POST /mcp`: MCP's Streamable HTTP, JSON or (`sse=True`) SSE answers: `initialize`,
  `notifications/initialized`, `tools/list` (`tools`, changeable at any time, or a host's own in
  `host_tools`), `tools/call`
  (recorded in `calls`, answered "<tool> got <arguments>", or by `answers[tool](arguments)`: the
  call's whole result, e.g. `{"structuredContent": …}`, as Gmail's and Calendar's servers answer).
  Signed in by `auth`: "none", "token" (the header `token_header` must hold `token`) or "oauth"
  (a bearer access token it issued).
- OAuth: `/.well-known/oauth-protected-resource[/mcp]`, `/.well-known/oauth-authorization-server`,
  `POST /register` (dynamic registration, unless `registration=False`), `GET /authorize` (consents
  at once: a redirect back with a code, or `error=access_denied` when `deny`), `POST /token`
  (the code with its PKCE verifier, or a refresh token; `rotate` hands out a new refresh token).
  It offers `scopes` (or a host's own in `host_scopes`), grants what was asked (or `grants`) and
  says so unless `says_scope=False`; a tool in `needs` is refused to a token without its scope.
"""

import base64
import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlencode

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send


def tool(
    name: str,
    description: str = "",
    *,
    read: bool = False,
    properties: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A tool as an MCP server lists it."""
    listed: dict[str, Any] = {
        "name": name,
        "description": description or f"The fake's {name}.",
        "inputSchema": {
            "type": "object",
            "properties": properties if properties is not None else {"query": {"type": "string"}},
        },
    }
    if read:
        listed["annotations"] = {"readOnlyHint": True}
    return listed


def default_tools() -> list[dict[str, Any]]:
    return [
        tool("search_tasks", "Searches the tasks.", read=True),
        tool("create_task", "Creates a task.", properties={"title": {"type": "string"}}),
    ]


GMAIL_HOST = "gmailmcp.googleapis.com"
# The fields of the real tools a Reply uses, as Gmail lists them (2026-12-25). `replyAll`, `cc`,
# `htmlBody` and the rest are left out: qbot sends none of them.
_ADDRESSES = {"type": "array", "items": {"type": "string"}}
_REPLY = {"messageId": {"type": "string"}, "to": _ADDRESSES, "body": {"type": "string"}}
_DRAFT = {
    "replyToMessageId": {"type": "string"},
    "to": _ADDRESSES,
    "subject": {"type": "string"},
    "body": {"type": "string"},
}


def _gmail_refusal(listed: list[dict[str, Any]], name: str, given: dict[str, Any]) -> str | None:
    """Gmail's words for a call whose arguments aren't the tool's, or None when they fit."""
    if name not in ("reply", "create_draft"):
        return None
    [fields] = [t["inputSchema"]["properties"] for t in listed if t["name"] == name]
    wrong = [
        f'Invalid JSON payload received. Unknown name "{field}": Cannot find field.'
        for field in given
        if field not in fields
    ] + [
        f"Invalid value at '{field}'."
        for field, value in given.items()
        if field in fields and isinstance(value, list) != (fields[field]["type"] == "array")
    ]
    return " ".join(wrong) or None


def gmail_tools() -> list[dict[str, Any]]:
    """A fake Gmail's tools, with the real argument shapes (`qbot.replies.gmail`)."""
    return [
        tool("search_threads", "Searches Gmail threads.", read=True),
        tool("get_thread", "Reads one Gmail thread.", read=True),
        tool("reply", "Replies to a Gmail thread.", properties=_REPLY),
        tool("create_draft", "Saves a draft in Gmail.", properties=_DRAFT),
    ]


@dataclass
class Call:
    host: str
    tool: str
    arguments: dict[str, Any]


@dataclass
class FakeMcp:
    tools: list[dict[str, Any]] = field(default_factory=default_tools)
    # Another tool list for one host: the e2e app's Gmail (`gmail_tools()`) beside the rest.
    host_tools: dict[str, list[dict[str, Any]]] = field(
        default_factory=dict[str, list[dict[str, Any]]]
    )
    auth: str = "oauth"
    token: str = "fake-header-token"  # noqa: S105 - a fake's, for tests
    token_header: str = "authorization"  # noqa: S105
    sse: bool = False
    registration: bool = True
    deny: bool = False
    rotate: bool = False
    # How long an access token says it lasts, in seconds.
    expires_in: int = 3600
    scopes: list[str] = field(default_factory=lambda: ["tasks"])
    host_scopes: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    # The scopes granted whatever was asked, as the Owner unticking some, or a server that adds
    # to what it granted before; None: what was asked.
    grants: list[str] | None = None
    says_scope: bool = True
    # The scope a tool's call needs, by tool.
    needs: dict[str, str] = field(default_factory=dict[str, str])
    # What each sign-in asked for, and what each token may do.
    asked_scopes: list[list[str]] = field(default_factory=list[list[str]])
    scope_of: dict[str, str] = field(default_factory=dict[str, str])
    calls: list[Call] = field(default_factory=list[Call])
    # Tools a person must confirm (MCP 2026-07-28 form elicitation, as Gmail does): the message
    # asked, by tool. `asked` holds what each open question is about, by its request state.
    confirms: dict[str, str] = field(default_factory=dict[str, str])
    asked: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    always: set[str] = field(default_factory=set[str])
    # An HTTP error every tools/call is answered with: its status, content type and body.
    http_error: tuple[int, str, str] | None = None
    answers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = field(
        default_factory=dict[str, Callable[[dict[str, Any]], dict[str, Any]]]
    )
    # What the token endpoint and the server saw, for tests.
    access_tokens: set[str] = field(default_factory=set[str])
    refresh_tokens: set[str] = field(default_factory=set[str])
    clients: dict[str, str] = field(default_factory=dict[str, str])
    codes: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    refreshes: int = 0

    def __post_init__(self) -> None:
        self._app = Starlette(
            routes=[
                Route("/mcp", self._mcp, methods=["POST", "DELETE", "GET"]),
                Route("/.well-known/oauth-protected-resource", self._resource),
                Route("/.well-known/oauth-protected-resource/mcp", self._resource),
                Route("/.well-known/oauth-authorization-server", self._issuer),
                Route("/register", self._register, methods=["POST"]),
                Route("/authorize", self._authorize),
                Route("/token", self._token, methods=["POST"]),
            ]
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/fake-mcp/"):
            # The browser's way in (e2e): /fake-mcp/<host>/<path>.
            _, _, rest = scope["path"].partition("/fake-mcp/")
            host, _, path = rest.partition("/")
            headers = [(k, v) for k, v in scope["headers"] if k != b"host"]
            scope = {**scope, "path": "/" + path, "headers": [*headers, (b"host", host.encode())]}
        await self._app(scope, receive, send)

    def revoke_access(self) -> None:
        """Every access token stops working (a refresh still works)."""
        self.access_tokens.clear()

    def revoke_refresh(self) -> None:
        self.refresh_tokens.clear()

    # --- MCP ---

    def _signed_in(self, request: Request) -> bool:
        if self.auth == "none":
            return True
        given = request.headers.get(self.token_header, "")
        if self.auth == "token":
            bearer = self.token_header.lower() == "authorization"
            expected = f"Bearer {self.token}" if bearer else self.token
            return given == expected
        scheme, _, value = given.partition(" ")
        return scheme.lower() == "bearer" and value in self.access_tokens

    async def _mcp(self, request: Request) -> Response:
        if not self._signed_in(request):
            # An OAuth server names its metadata, as MCP asks (RFC 9728); a token server doesn't.
            challenge = "Bearer"
            if self.auth == "oauth":
                host = request.headers.get("host", "")
                metadata = f"https://{host}/.well-known/oauth-protected-resource/mcp"
                challenge = f'Bearer resource_metadata="{metadata}"'
            return Response(status_code=401, headers={"www-authenticate": challenge})
        if request.method != "POST":
            return Response(status_code=200)
        message: dict[str, Any] = json.loads(await request.body())
        method = message.get("method")
        if "id" not in message:
            return Response(status_code=202)
        headers: dict[str, str] = {}
        if method == "initialize":
            result: Any = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-mcp", "version": "1"},
            }
            headers["mcp-session-id"] = "fake-session"
        elif method == "tools/list":
            result = {"tools": self.host_tools.get(request.headers.get("host", ""), self.tools)}
        elif method == "tools/call":
            params: dict[str, Any] = message["params"]
            name = str(params["name"])
            arguments: dict[str, Any] = params.get("arguments", {})
            if name in self.confirms and name not in self.always:
                stopped = self._confirmed(request, message["id"], params)
                if stopped is not None:
                    return stopped
            _, _, access = request.headers.get("authorization", "").partition(" ")
            if name in self.needs and self.needs[name] not in self.scope_of[access].split():
                challenge = f'Bearer error="insufficient_scope", scope="{self.needs[name]}"'
                return Response(status_code=403, headers={"www-authenticate": challenge})
            self.calls.append(Call(request.headers.get("host", ""), name, arguments))
            if self.http_error is not None:
                status, kind, words = self.http_error
                return Response(words, status_code=status, media_type=kind)
            text = f"{name} got {json.dumps(arguments, sort_keys=True)}"
            result = {"content": [{"type": "text", "text": text}, {"type": "image", "data": "x"}]}
            host = request.headers.get("host", "")
            listed = self.host_tools.get(host, self.tools)
            refusal = _gmail_refusal(listed, name, arguments) if host == GMAIL_HOST else None
            if name in self.answers:
                result = self.answers[name](arguments)
            elif refusal is not None:
                result = {"isError": True, "content": [{"type": "text", "text": refusal}]}
        else:
            answer = {"jsonrpc": "2.0", "id": message["id"], "error": {"message": "unknown"}}
            return JSONResponse(answer)
        answer = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if self.sse:
            ping: dict[str, Any] = {
                "jsonrpc": "2.0",
                "method": "notifications/message",
                "params": {},
            }
            body = f"event: message\ndata: {json.dumps(ping)}\n\ndata: {json.dumps(answer)}\n\n"
            return Response(body, media_type="text/event-stream", headers=headers)
        return JSONResponse(answer, headers=headers)

    def _confirmed(self, request: Request, message_id: Any, params: dict[str, Any]) -> Any:
        """The answer to a call a person must confirm first, or None once they allowed it."""

        def error(code: int, words: str) -> Response:
            body = {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": words}}
            return JSONResponse(body, status_code=400)

        def result(value: dict[str, Any]) -> Response:
            return JSONResponse({"jsonrpc": "2.0", "id": message_id, "result": value})

        name = str(params["name"])
        meta: dict[str, Any] = params.get("_meta", {})
        capabilities = meta.get("io.modelcontextprotocol/clientCapabilities", {})
        if "elicitation" not in capabilities:
            return error(-32021, "This action requires user confirmation.")
        said = [
            request.headers.get(header)
            for header in ("mcp-protocol-version", "mcp-method", "mcp-name", "mcp-session-id")
        ]
        if said != ["2026-07-28", "tools/call", name, None]:
            return error(-32020, f"Wrong headers: {said}")
        call = {"name": name, "arguments": params["arguments"]}
        state = params.get("requestState")
        if state is None:
            state = json.dumps({"elicitationId": secrets.token_hex(8)})
            self.asked[state] = call
            choice = {
                "type": "string",
                "title": "Approval",
                "enum": ["ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"],
                "enumNames": ["Allow once", "Always allow this tool", "Don't allow"],
            }
            schema = {
                "type": "object",
                "required": ["approval_choice"],
                "properties": {"approval_choice": choice},
            }
            asking = {"mode": "form", "message": self.confirms[name], "requestedSchema": schema}
            inputs = {"approval_choice": {"method": "elicitation/create", "params": asking}}
            return result(
                {"resultType": "input_required", "inputRequests": inputs, "requestState": state}
            )
        if self.asked.pop(state, None) != call:
            return error(-32602, "That isn't the call that was asked about.")
        answer = params["inputResponses"]["approval_choice"]
        picked = answer.get("content", {}).get("approval_choice")
        if answer["action"] == "accept" and picked in ("ALLOW_ONCE", "ALLOW_TOOL_ALWAYS"):
            if picked == "ALLOW_TOOL_ALWAYS":
                self.always.add(name)
            return None
        words = "Action canceled. The user declined the confirmation request."
        return result({"isError": True, "content": [{"type": "text", "text": words}]})

    # --- OAuth ---

    def _base(self, request: Request) -> str:
        return f"https://{request.headers.get('host', '')}"

    def _offered(self, request: Request) -> list[str]:
        return self.host_scopes.get(request.headers.get("host", ""), self.scopes)

    async def _resource(self, request: Request) -> Response:
        if self.auth != "oauth":
            return Response(status_code=404)
        base = self._base(request)
        return JSONResponse(
            {
                "resource": f"{base}/mcp",
                "authorization_servers": [base],
                "scopes_supported": self._offered(request),
            }
        )

    async def _issuer(self, request: Request) -> Response:
        base = self._base(request)
        metadata: dict[str, Any] = {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": [*self._offered(request), "offline_access"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
        }
        if self.registration:
            metadata["registration_endpoint"] = f"{base}/register"
        return JSONResponse(metadata)

    async def _register(self, request: Request) -> Response:
        body: dict[str, Any] = json.loads(await request.body())
        client_id = "client-" + secrets.token_hex(4)
        self.clients[client_id] = str(body["redirect_uris"][0])
        return JSONResponse({"client_id": client_id}, status_code=201)

    async def _authorize(self, request: Request) -> Response:
        query = request.query_params
        redirect = query["redirect_uri"]
        if self.deny:
            back = {"error": "access_denied", "state": query["state"]}
            return RedirectResponse(f"{redirect}?{urlencode(back)}", status_code=302)
        code = "code-" + secrets.token_hex(8)
        asked = query.get("scope", "").split()
        self.asked_scopes.append(asked)
        self.codes[code] = {
            "client_id": query["client_id"],
            "challenge": query["code_challenge"],
            "redirect_uri": redirect,
            "resource": query["resource"],
            "scope": " ".join(asked if self.grants is None else self.grants),
        }
        back = {"code": code, "state": query["state"], "iss": self._base(request)}
        return RedirectResponse(f"{redirect}?{urlencode(back)}", status_code=302)

    def _tokens(self, scope: str, refresh: str | None = None) -> dict[str, Any]:
        access = "access-" + secrets.token_hex(8)
        self.access_tokens.add(access)
        self.scope_of[access] = scope
        answer: dict[str, Any] = {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": self.expires_in,
        }
        if self.says_scope:
            answer["scope"] = scope
        if refresh is not None:
            answer["refresh_token"] = refresh
            self.scope_of[refresh] = scope
        return answer

    async def _token(self, request: Request) -> Response:
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if form.get("grant_type") == "authorization_code":
            issued = self.codes.pop(form.get("code", ""), None)
            verifier = form.get("code_verifier", "")
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            if (
                issued is None
                or issued["challenge"] != challenge
                or issued["redirect_uri"] != form.get("redirect_uri")
                or issued["client_id"] != form.get("client_id")
            ):
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            refresh = "refresh-" + secrets.token_hex(8)
            self.refresh_tokens.add(refresh)
            return JSONResponse(self._tokens(issued["scope"], refresh))
        if form.get("grant_type") == "refresh_token":
            given = form.get("refresh_token", "")
            if given not in self.refresh_tokens:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            self.refreshes += 1
            if self.rotate:
                self.refresh_tokens.discard(given)
                rotated = "refresh-" + secrets.token_hex(8)
                self.refresh_tokens.add(rotated)
                return JSONResponse(self._tokens(self.scope_of[given], rotated))
            return JSONResponse(self._tokens(self.scope_of[given]))
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
