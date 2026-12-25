"""qbot's Slack app as the app runs it (`app.state.slack`): connected over Socket Mode while its two
tokens are in the Keychain, with the Owner's claim, and its Surface's deliveries."""

import asyncio
import logging
import sqlite3
from pathlib import Path
from typing import Any, Literal

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.hearing.hearing import Ears
from qbot.secret_store import SecretStore
from qbot.slack.api import SlackApi, SlackWeb, WebSlackApi
from qbot.slack.connection import (
    APP_TOKEN_SECRET,
    BOT_TOKEN_SECRET,
    TokenCheck,
    check_tokens,
)
from qbot.slack.socket_mode import Connect, SocketMode, connect_websocket
from qbot.slack.surface import SlackSurface, Where
from qbot.surfaces import owners, places
from qbot.surfaces.actions import Switches
from qbot.surfaces.owners import SIX_DIGITS, OneTimeCode
from qbot.tasks.service import TaskService

log = logging.getLogger("qbot.slack")

type State = Literal["off", "connecting", "connected", "failed"]


class SlackService:
    def __init__(
        self,
        *,
        database: Database,
        tasks: TaskService,
        clock: Clock,
        secret_store: SecretStore,
        web: SlackWeb,
        data_dir: Path,
        origin: str,
        hearing: Ears,
        mcp: Switches,
        connect: Connect = connect_websocket,
    ) -> None:
        self._database = database
        self._origin = origin
        self._hearing = hearing
        self._mcp = mcp
        self._data_dir = data_dir
        self._tasks = tasks
        self._clock = clock
        self._secrets = secret_store
        self._web = web
        self._connect = connect
        self.claims = OneTimeCode(SIX_DIGITS, clock)
        self.surface: SlackSurface | None = None
        self._socket: SocketMode | None = None
        self._boot: asyncio.Task[None] | None = None
        self._bot_user_id: str | None = None
        self.state: State = "off"
        self.problem: str | None = None
        self.workspace: str | None = None
        self.bot: str | None = None
        self.retry_first: float | None = None

    def attach(self, api: SlackApi) -> SlackSurface:
        """qbot's Slack Surface, writing to Slack through `api` (a fake in tests)."""
        self.surface = SlackSurface(
            database=self._database,
            tasks=self._tasks,
            clock=self._clock,
            api=api,
            claims=self.claims,
            data_dir=self._data_dir,
            origin=self._origin,
            hearing=self._hearing,
            mcp=self._mcp,
        )
        return self.surface

    async def start(self) -> None:
        """As the app starts: connects if both tokens are in the Keychain, in the background."""
        bot, app = await asyncio.gather(
            asyncio.to_thread(self._read, BOT_TOKEN_SECRET),
            asyncio.to_thread(self._read, APP_TOKEN_SECRET),
        )
        if bot and app:
            await self._use(bot, app, check=None)

    def _read(self, name: str) -> str | None:
        try:
            return self._secrets.read(name)
        except Exception:
            log.exception("Couldn't read %s from the Keychain", name)
            return None

    async def connect(self, bot_token: str, app_token: str) -> TokenCheck:
        """Checks the pasted tokens with Slack; if both work, keeps them in the Keychain and
        connects with them. The check says why not, in words."""
        check = await check_tokens(self._web, bot_token, app_token)
        if not check.ok:
            return check
        bot, app = bot_token.strip(), app_token.strip()
        await asyncio.to_thread(self._secrets.write, BOT_TOKEN_SECRET, bot)
        await asyncio.to_thread(self._secrets.write, APP_TOKEN_SECRET, app)
        async with self._database.transaction() as db:
            for name in (BOT_TOKEN_SECRET, APP_TOKEN_SECRET):
                db.execute(
                    "INSERT INTO secrets (name, updated_at) VALUES (?, ?) ON CONFLICT (name) "
                    "DO UPDATE SET updated_at = excluded.updated_at",
                    (name, timestamp(self._clock())),
                )
        await self._use(bot, app, check=check)
        return check

    async def disconnect(self) -> None:
        """Forgets the tokens: qbot's Slack app stops answering."""
        await self._stop()
        self.surface = None
        self.state, self.problem, self.workspace, self.bot = "off", None, None, None
        for name in (BOT_TOKEN_SECRET, APP_TOKEN_SECRET):
            await asyncio.to_thread(self._secrets.delete, name)
        async with self._database.transaction() as db:
            db.execute(
                "DELETE FROM secrets WHERE name IN (?, ?)", (BOT_TOKEN_SECRET, APP_TOKEN_SECRET)
            )

    async def _use(self, bot: str, app: str, *, check: TokenCheck | None) -> None:
        await self._stop()
        self.attach(WebSlackApi(self._web, bot))
        self.state, self.problem = "connecting", None
        if check is not None:
            self.workspace, self.bot, self._bot_user_id = (
                check.workspace,
                check.bot,
                check.bot_user_id,
            )
        self._boot = asyncio.create_task(self._run(bot, app, known=check is not None))

    async def _run(self, bot: str, app: str, *, known: bool) -> None:
        if not known:
            answer = await self._web.call("auth.test", bot, {})
            if answer.get("ok"):
                self.workspace = str(answer.get("team") or "your workspace")
                self.bot = str(answer.get("user") or "bot")
                self._bot_user_id = str(answer.get("user_id") or "") or None
        socket = SocketMode(
            web=self._web,
            app_token=app,
            handle=self._handle,
            connect=self._connect,
            on_state=self._on_state,
        )
        if self.retry_first is not None:
            socket.retry_first = self.retry_first
        self._socket = socket
        socket.start()

    def _on_state(self, state: str, problem: str | None) -> None:
        if state in ("connecting", "connected", "failed"):
            self.state = state  # pyright: ignore[reportAttributeAccessIssue]
        self.problem = problem

    async def _handle(self, kind: str, payload: dict[str, Any]) -> None:
        surface = self.surface
        if surface is None:
            return
        if kind == "events_api":
            event = payload.get("event")
            if isinstance(event, dict):
                await surface.on_event(event, self._bot_user_id)  # pyright: ignore[reportUnknownArgumentType]
        elif kind == "interactive" and payload.get("type") == "block_actions":
            await surface.on_block_actions(payload)

    def owner_thread(self, db: sqlite3.Connection) -> str | None:
        """Where a Schedule set on the Schedules page to answer on Slack answers
        (`schedules.thread`): the Owner's DM, each run a new message at its top level, as one
        asked for in the DM does. None until qbot's Slack app is set up and claimed."""
        if self.surface is None:
            return None
        owner = owners.owner(db, "slack")
        if owner is None:
            return None
        return places.schedule_thread("slack", Where(channel=owner).place)

    async def deliver(self) -> None:
        if self.surface is not None:
            await self.surface.deliver()

    async def _stop(self) -> None:
        if self._boot is not None:
            self._boot.cancel()
            await asyncio.gather(self._boot, return_exceptions=True)
            self._boot = None
        if self._socket is not None:
            await self._socket.stop()
            self._socket = None
        if self.surface is not None:
            await self.surface.aclose()

    async def aclose(self) -> None:
        await self._stop()
