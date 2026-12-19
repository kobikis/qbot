"""The relay passes TCP from the agent's network to the gateway's one port, both ways."""

import asyncio

import pytest

from qbot.agent.relay import relay
from support.fake_anthropic import free_port

pytestmark = pytest.mark.anyio


async def test_the_relay_passes_bytes_to_the_gateway_and_back() -> None:
    async def gateway(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"gateway got " + await reader.readline())
        await writer.drain()
        writer.close()

    target = await asyncio.start_server(gateway, "127.0.0.1", 0)
    gateway_port = target.sockets[0].getsockname()[1]
    listen = free_port()
    job = asyncio.create_task(
        relay(gateway_port, "127.0.0.1", listen_port=listen, listen_host="127.0.0.1")
    )
    await asyncio.sleep(0.1)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", listen)
        writer.write(b"hello\n")
        await writer.drain()
        assert await reader.read() == b"gateway got hello\n"
        writer.close()
    finally:
        job.cancel()
        target.close()
