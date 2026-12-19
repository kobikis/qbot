"""Slack's Socket Mode: qbot's app receives its events over a WebSocket it opens itself, so no
public URL is needed (decision Q14).

`apps.connections.open` (with the app token) hands out a `wss://` address; Slack then sends
envelopes on it: `hello`, `events_api` (a message or a mention), `interactive` (a button click)
and `disconnect` (connect again). Each envelope with an `envelope_id` is acknowledged at once, as
Slack wants within 3 seconds, and handled after. A dropped connection is opened again, waiting
longer after each failure (up to a minute).
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from websockets.asyncio.client import connect as websocket_connect
from websockets.exceptions import ConnectionClosed

from qbot.slack.api import SlackApiError, SlackWeb
from qbot.slack.connection import token_problem

log = logging.getLogger("qbot.slack")

RETRY_FIRST = 1.0
RETRY_MOST = 60.0


class SocketConnection(Protocol):
    async def recv(self) -> str | bytes: ...

    async def send(self, message: str) -> None: ...

    async def close(self) -> None: ...


type Connect = Callable[[str], Awaitable[SocketConnection]]
type Handle = Callable[[str, dict[str, Any]], Awaitable[None]]
"""An envelope's type (`events_api`, `interactive`) and payload."""


async def connect_websocket(url: str) -> SocketConnection:
    return await websocket_connect(url, max_size=2**22, open_timeout=15)


class SocketMode:
    """Keeps qbot's app connected to Slack until `stop()`. `state` says how it is going, and
    `problem` why it isn't connected, in words."""

    def __init__(
        self,
        *,
        web: SlackWeb,
        app_token: str,
        handle: Handle,
        connect: Connect = connect_websocket,
        on_state: Callable[[str, str | None], None] = lambda state, problem: None,
    ) -> None:
        self._web = web
        self._app_token = app_token
        self._handle = handle
        self._connect = connect
        self._on_state = on_state
        self._handlers: set[asyncio.Task[None]] = set()
        self._run: asyncio.Task[None] | None = None
        self.retry_first = RETRY_FIRST

    def start(self) -> None:
        self._run = asyncio.create_task(self._forever())

    async def stop(self) -> None:
        jobs = [*([self._run] if self._run is not None else []), *self._handlers]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def _forever(self) -> None:
        wait = self.retry_first
        while True:
            try:
                connected = await self._once()
            except asyncio.CancelledError:
                raise
            except SlackApiError as refused:
                self._on_state("failed", token_problem("app", refused.code))
                connected = False
            except Exception:
                log.exception("Slack's Socket Mode connection failed")
                self._on_state("connecting", "Lost the connection to Slack; trying again.")
                connected = False
            wait = self.retry_first if connected else min(wait * 2, RETRY_MOST)
            await asyncio.sleep(wait)

    async def _once(self) -> bool:
        """One connection, until Slack closes it or asks qbot to reconnect. True once it got
        Slack's hello."""
        answer = await self._web.call("apps.connections.open", self._app_token, {})
        url = answer.get("url")
        if not answer.get("ok") or not isinstance(url, str):
            raise SlackApiError(str(answer.get("error") or "no_url"))
        connection = await self._connect(url)
        hello = False
        try:
            while True:
                raw = await connection.recv()
                try:
                    envelope = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(envelope, dict):
                    continue
                envelope_dict: dict[str, Any] = envelope  # pyright: ignore[reportUnknownVariableType]
                kind = envelope_dict.get("type")
                if kind == "hello":
                    hello = True
                    self._on_state("connected", None)
                    continue
                if kind == "disconnect":
                    return hello
                envelope_id = envelope_dict.get("envelope_id")
                if isinstance(envelope_id, str):
                    await connection.send(json.dumps({"envelope_id": envelope_id}))
                payload = envelope_dict.get("payload")
                if isinstance(kind, str) and isinstance(payload, dict):
                    self._spawn(kind, payload)  # pyright: ignore[reportUnknownArgumentType]
        except ConnectionClosed, ConnectionError:
            return hello
        finally:
            await connection.close()

    def _spawn(self, kind: str, payload: dict[str, Any]) -> None:
        async def handle() -> None:
            try:
                await self._handle(kind, payload)
            except Exception:
                log.exception("qbot's Slack app couldn't handle a %s envelope", kind)

        job = asyncio.create_task(handle())
        self._handlers.add(job)
        job.add_done_callback(self._handlers.discard)
