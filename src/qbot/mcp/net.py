"""Where qbot's MCP client may connect (ADR-0004): HTTPS servers on the public internet only.

A connection's address, and every URL its sign-in metadata names, must be `https://` with a host
that could be public by its name (`url_problem`). When qbot connects, the name is resolved and
**every** address it resolves to must be public (not this Mac, the LAN, the tailnet, Docker,
link-local or multicast), and the connection is made to the address checked, so a second lookup
can't swap it (`CheckedBackend`); TLS still checks the certificate against the name. Nothing
follows a redirect, and no proxy from the environment is used.

Tests reach a fake MCP server through `httpx.ASGITransport` instead (`McpHttp(transport=...)`),
so these checks are tested on their own (`tests/test_mcp_net.py`).
"""

import ipaddress
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, cast
from urllib.parse import urlsplit

import anyio
import httpcore
import httpx

NOT_PUBLIC = (
    "isn't on the public internet: qbot reaches MCP servers only there, never this Mac, the "
    "local network, the tailnet or Docker."
)
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".ts.net")

type Resolve = Callable[[str, int], Awaitable[list[str]]]


def is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def could_be_public(host: str) -> bool:
    """Whether `host` could be on the public internet by its name alone: a public address, or a
    dotted name that isn't this Mac's, the LAN's or the tailnet's (`.local`, `.ts.net`…). The
    Browser's proxy checks names the same way (`qbot.browser.proxy`)."""
    host = host.lower().removesuffix(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return is_public_address(host)
    return not (host == "localhost" or "." not in host or host.endswith(_LOCAL_SUFFIXES))


def host_problem(host: str) -> str | None:
    """Why `host` can't be an MCP server's by its name alone, if it can't."""
    host = host.lower().removesuffix(".")
    return None if could_be_public(host) else f"{host} {NOT_PUBLIC}"


def url_host(url: str) -> str:
    """The host (and port, if it names one) `url` is on."""
    return urlsplit(url).netloc


def url_problem(url: str, what: str = "The connection's address") -> str | None:
    """Why `url` can't be reached by qbot's MCP client by its text, if it can't."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError:
        return f"{what} must be a full https:// address."
    if len(url) > 2000 or not parts.netloc or parts.hostname is None:
        return f"{what} must be a full https:// address."
    if parts.scheme != "https":
        return f"{what} must be HTTPS: qbot reaches MCP servers over https:// only."
    if parts.username is not None or parts.password is not None:
        return f"{what} can't hold a user name or password."
    if parts.fragment:
        return f"{what} can't have a #fragment."
    return host_problem(parts.hostname)


async def system_resolve(host: str, port: int) -> list[str]:
    found = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(entry[4][0]) for entry in found]


class AddressRefused(httpcore.ConnectError):
    """The server's name resolved to an address that isn't public."""


class CheckedBackend(httpcore.AsyncNetworkBackend):
    """Connects only to public addresses: resolves the name, refuses it if any address isn't
    public, and connects to the first one checked."""

    def __init__(
        self, inner: httpcore.AsyncNetworkBackend | None = None, resolve: Resolve | None = None
    ) -> None:
        self._inner: httpcore.AsyncNetworkBackend = (
            inner
            if inner is not None
            else cast(httpcore.AsyncNetworkBackend, httpcore.AnyIOBackend())
        )
        self._resolve = resolve if resolve is not None else system_resolve

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = [host] if _is_ip(host) else await self._resolve(host, port)
        except OSError as error:
            raise httpcore.ConnectError(f"{host} couldn't be found.") from error
        if not addresses:
            raise httpcore.ConnectError(f"{host} couldn't be found.")
        refused = next((a for a in addresses if not is_public_address(a)), None)
        if refused is not None:
            raise AddressRefused(f"{host} resolves to {refused}, which {NOT_PUBLIC}")
        return await self._inner.connect_tcp(
            addresses[0],
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Iterable[Any] | None = None
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("qbot's MCP client never uses a Unix socket.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


class SharedTransport(httpx.AsyncBaseTransport):
    """One network for many clients at once. A client closes its transport when it is done, which
    closes every connection in the pool, also those other calls are waiting on; closing one of
    these leaves the pool open. Whoever owns the pool closes that."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._inner.handle_async_request(request)


def checked_transport() -> httpx.AsyncBaseTransport:
    """The real network under qbot's MCP client: HTTPS, public addresses only, no proxies."""
    transport = httpx.AsyncHTTPTransport(trust_env=False)
    pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl.create_default_context(),
        max_connections=20,
        # Dropped soon after a call: a server may close an idle connection without saying so.
        keepalive_expiry=5.0,
        network_backend=CheckedBackend(),
    )
    # httpx has no argument for the network backend: its pool is swapped for one that has.
    setattr(transport, "_pool", pool)  # noqa: B010
    return transport
