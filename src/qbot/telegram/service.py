"""Telegram's connection (ported from software-factory's `telegram-connector.ts` and
`telegram-connection.ts`): Settings → Telegram checks a bot token with `getMe`, keeps it in the
Keychain (`telegram-bot`), starts or stops long polling, and pairs the Owner with a one-time
code. The paired Owner's Telegram user id is kept in the Keychain too
(`telegram-owner-user-id`), and the bot answers only them. One change at a time. No token or
pairing code goes into a log line or an answer, other than the code to the Owner's own browser.

At start the app attaches the bot to the token the Keychain holds, if any."""

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.hearing.hearing import Ears
from qbot.secret_store import SecretError, SecretStore
from qbot.surfaces.owners import PAIRING_CODE, OneTimeCode
from qbot.tasks.service import TaskService
from qbot.telegram.api import BotApi, BotClient, TelegramUnreachable, is_bot_token, without_tokens
from qbot.telegram.bot import ALBUM_WAIT, RETRY_DELAY, TelegramBot, place
from qbot.telegram.polling import Polling

log = logging.getLogger("qbot.telegram")

TOKEN_SECRET = "telegram-bot"  # noqa: S105 (a name, not a value)
OWNER_SECRET = "telegram-owner-user-id"  # noqa: S105 (a name, not a value)

_WHERE = (
    "In Telegram, open @BotFather, send /newbot (or /token for a bot you have), and copy the "
    "token it gives you."
)
NO_TOKEN = f"Paste the bot token. {_WHERE}"
NOT_A_TOKEN = (
    "That isn't a bot token: one looks like 123456789:AAE… (digits, a colon, then letters). "
    + _WHERE
)
UNKNOWN_TOKEN = f"Telegram doesn't recognise this token: it was revoked, or mistyped. {_WHERE}"
LIMITED = "Telegram is limiting requests right now. Wait a minute and try again."
NOT_A_BOT = "Telegram says this token isn't a bot's. Make a bot with @BotFather and use its token."
CONNECT_FIRST = "Connect Telegram first."
PRIVACY_NOTE = (
    "Telegram bot chats are not end-to-end encrypted: Telegram's servers see everything you and "
    "qbot say there."
)

_USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,31}")
_USER_ID = re.compile(r"[1-9]\d{0,19}")

type State = Literal["not-connected", "connected", "needs-attention"]


class TelegramRefused(Exception):
    """Why Telegram can't be connected (or paired) now, in the Owner's words."""


class TelegramView(BaseModel):
    """Settings → Telegram: whether the bot runs, which bot, whether the Owner is paired."""

    state: State
    bot: str | None
    paired: bool
    problem: str | None
    privacy: str = PRIVACY_NOTE


class Pairing(BaseModel):
    code: str
    command: str
    expiresAt: str


async def check_token(api: BotApi, pasted: str) -> str:
    """The bot's username, after `getMe` ("a simple method for testing your bot's
    authentication token"). Raises `TelegramRefused` saying why the token won't do; the words
    never repeat it."""
    token = pasted.strip()
    if token == "":
        raise TelegramRefused(NO_TOKEN)
    if not is_bot_token(token):
        raise TelegramRefused(NOT_A_TOKEN)
    try:
        result = await api.call(token, "getMe")
    except TelegramUnreachable as unreachable:
        raise TelegramRefused(f"{unreachable} Check this Mac's connection and try again.") from None
    if not result.get("ok"):
        code = result.get("error_code")
        if code in (401, 404):
            raise TelegramRefused(UNKNOWN_TOKEN)
        if code == 429:
            raise TelegramRefused(LIMITED)
        why = without_tokens(str(result.get("description") or code or "no reason given"))
        raise TelegramRefused(f"Telegram refused the check ({why}). Try again.")
    me = result.get("result")
    me = me if isinstance(me, dict) else {}  # pyright: ignore[reportUnknownVariableType]
    username = me.get("username")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if (
        me.get("is_bot") is not True  # pyright: ignore[reportUnknownMemberType]
        or not isinstance(me.get("id"), int)  # pyright: ignore[reportUnknownMemberType]
        or not isinstance(username, str)
        or _USERNAME.fullmatch(username) is None
    ):
        raise TelegramRefused(NOT_A_BOT)
    return username


class TelegramService:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        tasks: TaskService,
        secret_store: SecretStore,
        api: BotApi,
        data_dir: Path,
        origin: str,
        hearing: Ears,
    ) -> None:
        self._database = database
        self._clock = clock
        self._tasks = tasks
        self._secrets = secret_store
        self.api = api
        self._data_dir = data_dir
        self._origin = origin
        self._hearing = hearing
        self._pairing = OneTimeCode(PAIRING_CODE, clock)
        self._lock = asyncio.Lock()
        self._bot: TelegramBot | None = None
        self._polling: Polling | None = None
        self._username: str | None = None
        self._owner: int | None = None
        self._problem: str | None = None
        # Tests shorten these.
        self.album_wait = ALBUM_WAIT
        self.retry_delay = RETRY_DELAY
        self.poll_seconds = 25

    def view(self) -> TelegramView:
        running = self._bot is not None
        state: State = (
            "needs-attention"
            if self._problem is not None
            else "connected"
            if running
            else "not-connected"
        )
        return TelegramView(
            state=state,
            bot=self._username if running or self._problem else None,
            paired=self._owner is not None,
            problem=self._problem,
        )

    @property
    def bot(self) -> TelegramBot | None:
        return self._bot

    def owner_thread(self) -> str | None:
        """Where a Schedule set on the Schedules page to answer on Telegram answers
        (`schedules.thread`): the Owner's chat, while the bot runs and the Owner is paired."""
        if self._bot is None or self._owner is None:
            return None
        return place(self._owner)

    # --- The Keychain, in worker threads (the Keychain answers through a process) ---

    async def _read(self, name: str) -> str | None:
        try:
            return await asyncio.to_thread(self._secrets.read, name)
        except SecretError as error:
            log.warning("Couldn't read %s from the Keychain: %s", name, error)
            return None

    def _listed(self, name: str, saved: bool) -> None:
        with self._database.connect() as db:
            if saved:
                db.execute(
                    "INSERT INTO secrets (name, updated_at) VALUES (?, ?) "
                    "ON CONFLICT (name) DO UPDATE SET updated_at = excluded.updated_at",
                    (name, timestamp(self._clock())),
                )
            else:
                db.execute("DELETE FROM secrets WHERE name = ?", (name,))

    async def _write(self, name: str, value: str) -> None:
        await asyncio.to_thread(self._secrets.write, name, value)
        await asyncio.to_thread(self._listed, name, True)

    async def _delete(self, name: str) -> None:
        await asyncio.to_thread(self._secrets.delete, name)
        await asyncio.to_thread(self._listed, name, False)

    async def _read_owner(self) -> None:
        stored = await self._read(OWNER_SECRET)
        self._owner = int(stored) if stored and _USER_ID.fullmatch(stored) else None

    # --- Running the bot ---

    async def start(self) -> None:
        """At app start: the bot on the token the Keychain holds, if any."""
        async with self._lock:
            token = await self._read(TOKEN_SECRET)
            if not token:
                return
            await self._read_owner()
            try:
                self._username = await check_token(self.api, token)
            except TelegramRefused as refused:
                self._problem = f"Telegram refused the bot token: {refused}"
                log.warning(self._problem)
                return
            self._run(token)

    def _run(self, token: str) -> None:
        client = BotClient(self.api, token)
        bot = TelegramBot(
            client=client,
            database=self._database,
            clock=self._clock,
            tasks=self._tasks,
            data_dir=self._data_dir,
            owner=lambda: self._owner,
            pair=self._redeem,
            origin=self._origin,
            hearing=self._hearing,
            album_wait=self.album_wait,
            retry_delay=self.retry_delay,
        )
        self._bot = bot
        self._problem = None
        self._polling = Polling(
            client,
            bot.handle,
            on_refused=self._refused,
            on_conflict=self._conflict,
            timeout_seconds=self.poll_seconds,
        )

    async def _halt(self) -> None:
        polling, bot = self._polling, self._bot
        self._polling, self._bot = None, None
        self._pairing.cancel()
        if polling is not None:
            await polling.stop()
        if bot is not None:
            await bot.stop()

    async def _refused(self, problem: str) -> None:
        """Telegram refused the token while polling: the bot stops, and the page says why."""
        self._problem = problem
        bot, self._bot, self._polling = self._bot, None, None
        if bot is not None:
            await bot.stop()

    def _conflict(self, problem: str | None) -> None:
        self._problem = problem

    async def connect(self, pasted: str) -> TelegramView:
        """Checks the token, starts long polling on it, then keeps it in the Keychain."""
        async with self._lock:
            token = pasted.strip()
            username = await check_token(self.api, token)
            await self._halt()
            await self._read_owner()
            try:
                await self._write(TOKEN_SECRET, token)
            except SecretError as error:
                raise TelegramRefused(f"Couldn't save Telegram's bot token: {error}") from None
            self._username = username
            self._run(token)
            return self.view()

    async def disconnect(self) -> TelegramView:
        """Stops long polling, deletes the bot's token and forgets the Owner."""
        async with self._lock:
            await self._halt()
            self._username, self._owner, self._problem = None, None, None
            try:
                for name in (TOKEN_SECRET, OWNER_SECRET):
                    await self._delete(name)
            except SecretError as error:
                self._problem = f"Telegram is off, but its token couldn't be deleted: {error}"
            return self.view()

    async def start_pairing(self) -> Pairing:
        """A new one-time pairing code, replacing any earlier one: it works once, for 10
        minutes. The code goes only to the Owner's browser, which asked for it."""
        async with self._lock:
            if self._bot is None:
                raise TelegramRefused(CONNECT_FIRST)
            code, expires_at = self._pairing.start()
            return Pairing(code=code, command=f"/pair {code}", expiresAt=_iso(expires_at))

    async def _redeem(self, code: str, user_id: int) -> bool:
        """Tries a pairing code for a Telegram user; True if it made them the Owner."""
        if self._pairing.attempt(code) != "ok":
            return False
        try:
            await self._write(OWNER_SECRET, str(user_id))
        except SecretError as error:
            log.warning("Couldn't keep Telegram's owner: %s", error)
            return False
        self._owner = user_id
        return True

    async def sweep(self) -> None:
        if self._bot is not None:
            await self._bot.sweep()

    async def stop(self) -> None:
        """Stops polling without changing anything stored, as the app shuts down."""
        async with self._lock:
            await self._halt()


def _iso(at: datetime) -> str:
    return timestamp(at)
