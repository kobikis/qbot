"""The Browser's only way out (qbot#57, ADR-0007): the app's filtering proxy allows `CONNECT` to
public addresses on port 443 and nothing else, checks every address a name resolves to on every
connection (a redirect's is a connection of its own), and connects to the address it checked.

Names are resolved by a fake, and "the site" is an echo server on loopback, so nothing here
leaves the Mac."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest

from qbot.browser.proxy import BrowserProxy

pytestmark = pytest.mark.anyio

PUBLIC = "93.184.215.14"
OTHER_PUBLIC = "151.101.1.69"


@dataclass
class Net:
    """The DNS the proxy asks, and every connection it makes."""

    names: dict[str, list[list[str]]] = field(default_factory=dict[str, list[list[str]]])
    asked: list[str] = field(default_factory=list[str])
    connected: list[tuple[str, int]] = field(default_factory=list[tuple[str, int]])
    site_port: int = 0

    async def resolve(self, host: str, port: int) -> list[str]:
        self.asked.append(host)
        answers = self.names.get(host)
        if not answers:
            raise OSError("not found")
        return answers.pop(0) if len(answers) > 1 else answers[0]

    async def connect(
        self, address: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        self.connected.append((address, port))
        return await asyncio.open_connection("127.0.0.1", self.site_port)


async def _echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(b"site:" + data)
        await writer.drain()
    writer.close()


@asynccontextmanager
async def serving(net: Net) -> AsyncGenerator[int]:
    site = await asyncio.start_server(_echo, "127.0.0.1", 0)
    net.site_port = site.sockets[0].getsockname()[1]
    proxy = BrowserProxy(resolve=net.resolve, connect=net.connect)
    await proxy.start("127.0.0.1", 0)
    assert proxy.port is not None
    try:
        yield proxy.port
    finally:
        await proxy.aclose()
        site.close()
        await site.wait_closed()


async def ask(port: int, head: str) -> tuple[str, asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(head.encode())
    await writer.drain()
    status = (await reader.readuntil(b"\r\n")).decode().strip()
    return status, reader, writer


async def status_of(port: int, head: str) -> str:
    status, _, writer = await ask(port, head)
    writer.close()
    return status


def connect(authority: str) -> str:
    return f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n"


async def test_a_public_name_on_443_is_tunnelled_to_the_address_that_was_checked() -> None:
    net = Net(names={"stays.example": [[PUBLIC]]})
    async with serving(net) as port:
        status, reader, writer = await ask(port, connect("stays.example:443"))
        assert status == "HTTP/1.1 200 Connection Established"
        await reader.readuntil(b"\r\n")  # The blank line ending the proxy's answer.

        writer.write(b"hello")
        await writer.drain()
        assert await reader.readexactly(10) == b"site:hello"
        writer.close()

    assert net.connected == [(PUBLIC, 443)]  # The address, not the name looked up again.


@pytest.mark.parametrize(
    "head",
    [
        "GET http://stays.example/ HTTP/1.1\r\nHost: stays.example\r\n\r\n",
        "POST https://stays.example/ HTTP/1.1\r\n\r\n",
        "CONNECT stays.example:443 SPDY/3\r\n\r\n",
    ],
)
async def test_anything_but_connect_is_refused(head: str) -> None:
    net = Net(names={"stays.example": [[PUBLIC]]})
    async with serving(net) as port:
        assert (await status_of(port, head)).startswith("HTTP/1.1 405")
    assert net.connected == []


@pytest.mark.parametrize(
    "authority", ["stays.example:80", "stays.example:8443", "stays.example:22"]
)
async def test_any_port_but_443_is_refused(authority: str) -> None:
    net = Net(names={"stays.example": [[PUBLIC]]})
    async with serving(net) as port:
        assert (await status_of(port, connect(authority))).startswith("HTTP/1.1 403")
    assert net.connected == []


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "127.0.0.1",
        "[::1]",
        "10.0.0.8",
        "192.168.1.1",
        "172.17.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "printer.local",
        "my-mac.tail1234.ts.net",
        "router",
        "host.docker.internal",
    ],
)
async def test_local_names_and_addresses_are_refused_before_any_lookup(host: str) -> None:
    net = Net()
    async with serving(net) as port:
        assert (await status_of(port, connect(f"{host}:443"))).startswith("HTTP/1.1 403")
    assert net.connected == []


@pytest.mark.parametrize(
    "addresses",
    [["10.0.0.8"], ["127.0.0.1"], ["fd00::1"], [PUBLIC, "192.168.1.20"], ["0.0.0.0"]],  # noqa: S104
)
async def test_a_name_that_resolves_to_any_address_that_isnt_public_is_refused(
    addresses: list[str],
) -> None:
    net = Net(names={"evil.example": [addresses]})
    async with serving(net) as port:
        assert (await status_of(port, connect("evil.example:443"))).startswith("HTTP/1.1 403")
    assert net.connected == []


async def test_a_name_that_isnt_found_is_refused() -> None:
    net = Net()
    async with serving(net) as port:
        assert (await status_of(port, connect("nowhere.example:443"))).startswith("HTTP/1.1 502")


async def test_a_redirect_is_a_new_connection_checked_afresh_so_rebinding_is_refused() -> None:
    # The site redirects to a name of its own, which answers public once, then the LAN.
    net = Net(
        names={
            "stays.example": [[PUBLIC]],
            "go.stays.example": [[OTHER_PUBLIC], ["192.168.1.1"]],
        }
    )
    async with serving(net) as port:
        assert await status_of(port, connect("stays.example:443")) == (
            "HTTP/1.1 200 Connection Established"
        )
        assert await status_of(port, connect("go.stays.example:443")) == (
            "HTTP/1.1 200 Connection Established"
        )
        assert (await status_of(port, connect("go.stays.example:443"))).startswith("HTTP/1.1 403")

    assert net.asked == ["stays.example", "go.stays.example", "go.stays.example"]
    assert net.connected == [(PUBLIC, 443), (OTHER_PUBLIC, 443)]


async def test_a_head_that_never_ends_is_dropped() -> None:
    net = Net()
    async with serving(net) as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"CONNECT " + b"a" * 20_000)
        await writer.drain()
        assert await reader.read() == b""
        writer.close()
    assert net.connected == []
