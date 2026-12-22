"""The Browser's only way out (ADR-0007): a filtering HTTPS proxy in the app.

The Browser's container is on an internal Docker network with no route anywhere. Its one exit is
a relay container (`qbot-browser-relay`, the agent's relay in the agent's own image) that passes
TCP to this proxy on the Mac's loopback. The browser is started with this as its proxy for every
connection, so each connection it makes, a redirect's or a script's too, is one `CONNECT` here:

- only `CONNECT host:443`: plain `http:`, any other method and any other port are refused;
- the name must look public, and **every** address it resolves to must be public (not this Mac,
  the LAN, the tailnet, Docker, link-local or multicast), as for MCP (`qbot.mcp.net`);
- the connection is made to the address checked, so a second lookup can't swap it;
- a redirect to another host is a new `CONNECT`, checked afresh; nothing is cached.

It reads nothing it passes (TLS goes end to end between the browser and the site) and adds
nothing to it: it holds no secret, so a hijacked browser gains only what any public site gives.
"""

import asyncio
import contextlib
import ipaddress
import logging
from collections.abc import Awaitable, Callable

from qbot.mcp.net import Resolve, could_be_public, is_public_address, system_resolve

log = logging.getLogger("qbot.browser.proxy")

DEFAULT_PROXY_PORT = 3181
MAX_HEAD = 8 * 1024
HEAD_SECONDS = 10.0
CONNECT_SECONDS = 10.0
# A tunnel nothing passes through for this long is closed.
IDLE_SECONDS = 300.0

type Connect = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


async def _open(address: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(address, port)


class Refusal(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _target(head: bytes) -> tuple[str, int]:
    """The host and port of a `CONNECT host:port HTTP/1.x` request's head."""
    line = head.split(b"\r\n", 1)[0].decode("latin-1")
    parts = line.split(" ")
    if len(parts) != 3 or parts[0] != "CONNECT" or not parts[2].startswith("HTTP/1."):
        raise Refusal(405, "only CONNECT to https is allowed")
    authority = parts[1]
    host, sep, port_text = authority.rpartition(":")
    if not sep or not port_text.isdigit():
        raise Refusal(400, "a CONNECT names host:port")
    host = host.removeprefix("[").removesuffix("]").lower()
    if int(port_text) != 443:
        raise Refusal(403, "only port 443 is allowed")
    if not host or len(host) > 253:
        raise Refusal(400, "a CONNECT names host:port")
    return host, 443


class BrowserProxy:
    def __init__(self, *, resolve: Resolve | None = None, connect: Connect | None = None) -> None:
        self._resolve = resolve if resolve is not None else system_resolve
        self._connect = connect if connect is not None else _open
        self._server: asyncio.Server | None = None

    async def checked_address(self, host: str, port: int) -> str:
        """The public address to connect to for `host`, or `Refusal` saying why not."""
        if not could_be_public(host):
            raise Refusal(403, f"{host} isn't on the public internet")
        try:
            ipaddress.ip_address(host)
            addresses = [host]
        except ValueError:
            try:
                addresses = await self._resolve(host, port)
            except OSError:
                addresses = []
        if not addresses:
            raise Refusal(502, f"{host} couldn't be found")
        refused = next((a for a in addresses if not is_public_address(a)), None)
        if refused is not None:
            raise Refusal(403, f"{host} resolves to an address that isn't public")
        return addresses[0]

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: asyncio.StreamWriter | None = None
        try:
            try:
                async with asyncio.timeout(HEAD_SECONDS):
                    head = await reader.readuntil(b"\r\n\r\n")
            except TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError:
                return
            try:
                host, port = _target(head)
                address = await self.checked_address(host, port)
                try:
                    async with asyncio.timeout(CONNECT_SECONDS):
                        up_reader, upstream = await self._connect(address, port)
                except OSError, TimeoutError:
                    raise Refusal(502, f"{host} didn't answer") from None
            except Refusal as refusal:
                log.info("Browser proxy refused: %s", refusal.reason)
                body = refusal.reason.encode()
                writer.write(
                    f"HTTP/1.1 {refusal.status} Refused\r\nContent-Type: text/plain\r\n"
                    f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                    + body
                )
                await writer.drain()
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(_pipe(reader, upstream), _pipe(up_reader, writer))
        except ConnectionError, OSError:
            pass
        finally:
            for end in (upstream, writer):
                if end is not None:
                    end.close()

    async def start(self, host: str, port: int) -> None:
        """Listens on `host:port` (the Mac's loopback), once."""
        if self._server is None:
            self._server = await asyncio.start_server(self.handle, host, port, limit=MAX_HEAD)

    @property
    def port(self) -> int | None:
        if self._server is None or not self._server.sockets:
            return None
        return int(self._server.sockets[0].getsockname()[1])

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            async with asyncio.timeout(IDLE_SECONDS):
                data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except ConnectionError, OSError, TimeoutError:
        pass
    finally:
        with contextlib.suppress(ConnectionError, OSError):
            if writer.can_write_eof():
                writer.write_eof()
