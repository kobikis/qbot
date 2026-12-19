"""How `python -m qbot` serves the app: one uvicorn server, two sockets on 127.0.0.1.

- `QBOT_PORT` (3100): the UI and its API, behind the local-only guard and the passkey session.
- `QBOT_GATEWAY_PORT` (3180): the gateway, the agent's only way out (ADR-0001, amendment).

A request goes to one app or the other by the port its socket was accepted on (the ASGI
`server` address, set by uvicorn from the socket, not from any header), so the gateway is never
reachable on the UI's port, nor the UI on the gateway's.
"""

import socket
from typing import Any

import uvicorn
from fastapi import FastAPI
from starlette.types import ASGIApp, Receive, Scope, Send

BIND_HOST = "127.0.0.1"


class PortDispatch:
    """Sends each connection to `gateway` if it came in on `gateway_port`, else to `ui`. The
    lifespan goes to `ui`, which owns the Tasks and the gateway."""

    def __init__(self, ui: ASGIApp, gateway: ASGIApp, gateway_port: int) -> None:
        self.ui = ui
        self.gateway = gateway
        self.gateway_port = gateway_port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        server: Any = scope.get("server")
        on_gateway = (
            scope["type"] != "lifespan" and server is not None and server[1] == self.gateway_port
        )
        await (self.gateway if on_gateway else self.ui)(scope, receive, send)


def _listening(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((BIND_HOST, port))
    return sock


def server(
    app: FastAPI, *, port: int, gateway_port: int, **config: Any
) -> tuple[uvicorn.Server, list[socket.socket]]:
    """The server and its two bound sockets: `server.run(sockets=...)` serves them."""
    dispatch = PortDispatch(app, app.state.gateway.app, gateway_port)
    built = uvicorn.Server(uvicorn.Config(dispatch, host=BIND_HOST, port=port, **config))
    return built, [_listening(port), _listening(gateway_port)]


def serve(app: FastAPI, *, port: int, gateway_port: int) -> None:
    built, sockets = server(app, port=port, gateway_port=gateway_port)
    built.run(sockets=sockets)
