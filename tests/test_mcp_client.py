"""qbot's MCP client against the fake MCP server (`support.fake_mcp`): the protocol, and the
network rules it connects under (`qbot.mcp.net`)."""

import anyio
import httpx
import pytest
from anyio.abc import SocketAttribute, SocketStream

from qbot.db import Database
from qbot.mcp import net
from qbot.mcp.client import McpFailure, session
from qbot.mcp.service import McpConnections, McpNetwork
from qbot.settings import Settings
from support.clients import FakeClock
from support.fake_mcp import FakeMcp, tool
from support.fakes import MemorySecretStore

pytestmark = pytest.mark.anyio

URL = "https://tasks.mcp.example/mcp"
TOKEN = {"authorization": "Bearer fake-header-token"}


def _http(fake: FakeMcp) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(fake))


@pytest.mark.parametrize("sse", [False, True])
async def test_it_lists_a_servers_tools_and_calls_one(sse: bool) -> None:
    fake = FakeMcp(auth="token", sse=sse)
    async with _http(fake) as http, session(http, URL, TOKEN) as opened:
        tools = await opened.list_tools()
        result = await opened.call_tool("create_task", {"title": "Pay rent"})
    assert [(t.name, t.kind) for t in tools] == [
        ("search_tasks", "read"),
        ("create_task", "action"),
    ]
    assert result.text == 'create_task got {"title": "Pay rent"}\n\n[image content, not shown]'
    assert not result.is_error
    assert [(c.host, c.tool, c.arguments) for c in fake.calls] == [
        ("tasks.mcp.example", "create_task", {"title": "Pay rent"})
    ]


@pytest.mark.parametrize(
    ("sent", "read"),
    [
        # Gmail answers in JSON laid out for a person: the gaps between its values go.
        (
            '{\n  "threads": [\n    {\n      "subject": "Two  gaps,\\n a \\"quote\\" :  x",\n'
            '      "size": 1.50\n    }\n  ],\n  "more": null\n}\n',
            '{"threads":[{"subject":"Two  gaps,\\n a \\"quote\\" :  x","size":1.50}],"more":null}',
        ),
        ("[\n  1,\n  2\n]", "[1,2]"),
        # Anything else is as the server sent it.
        ('{\n  "cut": "off', '{\n  "cut": "off'),
        ("Found:\n\n    two\n    lines", "Found:\n\n    two\n    lines"),
        ('{ "a": 1 }\n{ "a": 2 }', '{ "a": 1 }\n{ "a": 2 }'),
    ],
)
async def test_the_blank_space_between_a_json_answers_values_is_left_out(
    sent: str, read: str
) -> None:
    fake = FakeMcp(auth="token")
    fake.answers["search_tasks"] = lambda _: {"content": [{"type": "text", "text": sent}]}
    async with _http(fake) as http, session(http, URL, TOKEN) as opened:
        result = await opened.call_tool("search_tasks", {})
    assert result.text == read


async def test_a_refused_sign_in_is_said_without_the_token() -> None:
    fake = FakeMcp(auth="token")
    async with _http(fake) as http:
        with pytest.raises(McpFailure) as failed:
            async with session(http, URL, {"authorization": "Bearer wrong-secret"}):
                pass
    assert failed.value.refusal == "server-refused"
    assert failed.value.words == "The MCP server refused qbot's sign-in."
    assert not failed.value.offers_oauth


async def test_a_refusal_that_names_oauth_metadata_offers_oauth() -> None:
    async with _http(FakeMcp(auth="oauth")) as http:
        with pytest.raises(McpFailure) as failed:
            async with session(http, URL, {}):
                pass
    assert failed.value.refusal == "server-refused"
    assert failed.value.offers_oauth


@pytest.mark.parametrize(
    ("kind", "body", "said"),
    [
        (
            "application/json",
            '{"jsonrpc": "2.0", "id": 3, "error": {"code": -3, "message": "Bad\\n<b>to</b>"}}',
            " It said: Bad <b>to</b>",
        ),
        ("application/json", '[{"error": {"message": "Mail is off"}}]', " It said: Mail is off"),
        ("application/json", '{"error": "x", "error_description": "No"}', " It said: No"),
        (
            "application/json",
            '{"result": {"isError": true, "content": [{"type": "text", "text": "Full"}]}}',
            " It said: Full",
        ),
        ("text/plain", "Try later", " It said: Try later"),
        ("text/html", "<h1>Bad Request</h1>", ""),
        ("application/json", '{"error": {"message": 7}}', ""),
        ("application/json", "", ""),
        ("text/plain", "x" * 70_000, ""),
        # Never the credential qbot sent, should a server echo it.
        ("text/plain", "Unknown token fake-header-token", ""),
    ],
)
async def test_an_http_errors_reason_is_said_in_one_line(kind: str, body: str, said: str) -> None:
    fake = FakeMcp(auth="token", http_error=(400, kind, body))
    async with _http(fake) as http:
        with pytest.raises(McpFailure) as failed:
            async with session(http, URL, TOKEN) as opened:
                await opened.call_tool("create_task", {"title": "Pay rent"})
    assert failed.value.refusal == "server-error"
    assert failed.value.words == f"The MCP server answered with an HTTP error (400).{said}"


async def test_a_long_reason_is_cut_and_a_403_keeps_its_own() -> None:
    fake = FakeMcp(auth="token", http_error=(403, "text/plain", "Missing scope " * 50))
    async with _http(fake) as http:
        with pytest.raises(McpFailure) as failed:
            async with session(http, URL, TOKEN) as opened:
                await opened.call_tool("create_task", {})
    assert failed.value.refusal == "server-refused"
    assert failed.value.words.startswith(
        "The MCP server refused qbot's sign-in. It said: Missing scope"
    )
    assert len(failed.value.said) <= 200


async def test_tools_qbot_cant_keep_are_left_out_and_descriptions_are_cut() -> None:
    fake = FakeMcp(auth="none")
    fake.tools = [
        tool("has space"),
        {"name": "no_schema"},
        tool("long", "x" * 5000),
        tool("destructive", read=True),
    ]
    fake.tools[3]["annotations"]["destructiveHint"] = True
    async with _http(fake) as http, session(http, URL, {}) as opened:
        tools = await opened.list_tools()
    assert [t.name for t in tools] == ["long", "destructive"]
    assert len(tools[0].description) == 1000
    # A read only if readOnlyHint and not destructive.
    assert tools[1].kind == "action"


def test_an_address_must_be_https_on_the_public_internet() -> None:
    assert net.url_problem("https://mcp.notion.com/mcp") is None
    assert net.url_problem("http://mcp.notion.com/mcp") == (
        "The connection's address must be HTTPS: qbot reaches MCP servers over https:// only."
    )
    for host in ("localhost", "127.0.0.1", "10.0.0.5", "mac.local", "box", "100.100.1.1"):
        problem = net.url_problem(f"https://{host}/mcp")
        assert problem is not None, host
        assert "isn't on the public internet" in problem, host
    assert net.url_problem("https://user:pw@mcp.notion.com/") is not None


class _Inner:
    def __init__(self) -> None:
        self.connected: list[str] = []

    async def connect_tcp(self, host: str, port: int, **_: object) -> object:
        self.connected.append(host)
        return object()


async def test_it_connects_only_to_the_public_address_it_checked() -> None:
    inner = _Inner()

    async def resolve(host: str, port: int) -> list[str]:
        return {
            "good.example": ["93.184.215.14"],
            "rebound.example": ["93.184.215.14", "10.0.0.1"],
        }[host]

    backend = net.CheckedBackend(inner, resolve)  # pyright: ignore[reportArgumentType]
    await backend.connect_tcp("good.example", 443)
    assert inner.connected == ["93.184.215.14"]
    with pytest.raises(net.AddressRefused, match=r"resolves to 10\.0\.0\.1"):
        await backend.connect_tcp("rebound.example", 443)
    with pytest.raises(net.AddressRefused):
        await backend.connect_tcp("192.168.1.2", 443)
    assert inner.connected == ["93.184.215.14"]


async def test_a_call_that_ends_leaves_the_calls_beside_it_alone(
    settings: Settings, clock: FakeClock, secret_store: MemorySecretStore
) -> None:
    """A Task makes calls side by side, over real connections: the first to end must not close
    the ones the others wait on."""
    waiting, first_ended = anyio.Event(), anyio.Event()

    async def serve(stream: SocketStream) -> None:
        async with stream:
            asked = await stream.receive()
            if b"/slow" in asked:
                waiting.set()
                await first_ended.wait()
            await stream.send(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")

    database = Database(settings.db_path)
    database.migrate()
    connections = McpConnections(
        database=database,
        secret_store=secret_store,
        clock=clock,
        redirect_uri="http://localhost/signed-in",
        network=McpNetwork(transport=httpx.AsyncHTTPTransport()),
    )
    listener = await anyio.create_tcp_listener(local_host="127.0.0.1")
    port = listener.extra(SocketAttribute.local_port)  # noqa: S610 (anyio, not Django)
    answers: list[str] = []

    async def slow() -> None:
        async with connections.http() as http:
            answers.append((await http.get(f"http://127.0.0.1:{port}/slow")).text)

    with anyio.fail_after(10):
        async with listener, anyio.create_task_group() as group:
            group.start_soon(listener.serve, serve)
            async with anyio.create_task_group() as calls:
                calls.start_soon(slow)
                await waiting.wait()
                async with connections.http() as http:
                    await http.get(f"http://127.0.0.1:{port}/quick")
                first_ended.set()
            group.cancel_scope.cancel()
    await connections.aclose()

    assert answers == ["ok"]
