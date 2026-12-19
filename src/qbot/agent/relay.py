"""`python -m qbot.agent.relay <port> [host]`: the relay container's one job.

The agent's Docker network is internal, so it has no route out at all. The relay sits on it (as
`qbot-gateway`) and on its own egress network, and passes TCP from port 8080 to the gateway's
port on the Mac, which Docker Desktop reaches as host.docker.internal. It forwards to that one
port only, holds no secret, and reads nothing it passes.
"""

import asyncio
import sys

from qbot.agent.protocol import GATEWAY_CONTAINER_PORT

HOST_ADDRESS = "host.docker.internal"


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError, OSError:
        pass
    finally:
        # Half-close: the other direction may still be answering.
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except ConnectionError, OSError:
            pass


async def relay(
    port: int,
    host: str = HOST_ADDRESS,
    *,
    listen_port: int = GATEWAY_CONTAINER_PORT,
    listen_host: str = "0.0.0.0",  # noqa: S104 (in its container: the agent's network only)
) -> None:
    async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
        try:
            gateway_r, gateway_w = await asyncio.open_connection(host, port)
        except OSError:
            client_w.close()
            return
        try:
            await asyncio.gather(_pipe(client_r, gateway_w), _pipe(gateway_r, client_w))
        finally:
            gateway_w.close()
            client_w.close()

    server = await asyncio.start_server(handle, listen_host, listen_port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    target_port = int(sys.argv[1])
    target_host = sys.argv[2] if len(sys.argv) > 2 else HOST_ADDRESS
    asyncio.run(relay(target_port, target_host))
