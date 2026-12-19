"""Long polling (`getUpdates`), ported from software-factory's packages/telegram `polling.ts`: never
a webhook, so qbot needs no public address. Each poll waits up to `timeout_seconds` for updates
and passes the next offset, which confirms what was handled. On trouble it waits (as long as
Telegram's `retry_after` asks, else longer each time, up to a minute) and tries again; on a
refused token it stops and says so."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from qbot.telegram.api import BotClient, TelegramUnreachable, without_tokens

log = logging.getLogger("qbot.telegram")

# The updates the bot asks for: messages and button presses. Edits, channel posts and the rest
# never arrive.
ALLOWED_UPDATES = ["message", "callback_query"]
# 409s in a row before Settings → Telegram says another program uses the token.
CONFLICTS_BEFORE_WARNING = 3
IN_USE_ELSEWHERE = (
    "Another program is reading this bot's messages with the same token, so qbot may miss "
    "some. Stop it, or in Telegram send /revoke to @BotFather and connect the new token here."
)
REFUSED = (
    "Telegram refused the bot token: it was revoked, or isn't a bot's. Make a new one with "
    "@BotFather and connect Telegram again."
)

type Wait = Callable[[float], Coroutine[Any, Any, None]]


class Polling:
    """Polls until `stop()`. Updates are handled one at a time, in order; an update that fails
    is logged and confirmed anyway, so one bad update can't stall the bot."""

    def __init__(
        self,
        bot: BotClient,
        on_update: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        on_refused: Callable[[str], Awaitable[None]],
        on_conflict: Callable[[str | None], None],
        timeout_seconds: int = 25,
        wait: Wait = asyncio.sleep,
    ) -> None:
        self._bot = bot
        self._on_update = on_update
        self._on_refused = on_refused
        self._on_conflict = on_conflict
        self._timeout = timeout_seconds
        self._wait = wait
        self._stopping = False
        self._fetch: asyncio.Task[Any] | None = None
        self._loop: asyncio.Task[None] = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        """Stops polling: the poll in flight is cut off, and the update being handled finishes."""
        self._stopping = True
        if self._fetch is not None:
            self._fetch.cancel()
        if self._loop is not asyncio.current_task():
            await asyncio.gather(self._loop, return_exceptions=True)

    async def _pause(self, seconds: float) -> None:
        self._fetch = asyncio.get_running_loop().create_task(self._wait(seconds))
        try:
            await self._fetch
        except asyncio.CancelledError:
            if not self._stopping:
                raise

    async def _run(self) -> None:
        offset: int | None = None
        failures = 0
        conflicts = 0
        while not self._stopping:
            params: dict[str, Any] = {
                "timeout": self._timeout,
                "allowed_updates": ALLOWED_UPDATES,
            }
            if offset is not None:
                params["offset"] = offset
            self._fetch = asyncio.get_running_loop().create_task(
                self._bot.call("getUpdates", params, timeout=self._timeout + 15)
            )
            try:
                result = await self._fetch
            except asyncio.CancelledError:
                if self._stopping:
                    break
                raise
            except TelegramUnreachable as unreachable:
                failures += 1
                log.warning("Telegram long polling failed: %s", unreachable)
                await self._pause(min(60.0, 2.0 ** min(failures, 6)))
                continue
            except Exception as error:
                failures += 1
                log.warning("Telegram long polling failed: %s", type(error).__name__)
                await self._pause(min(60.0, 2.0 ** min(failures, 6)))
                continue
            if self._stopping:
                break
            if not result.get("ok"):
                code = result.get("error_code")
                if code in (401, 404):
                    log.warning(REFUSED)
                    await self._on_refused(REFUSED)
                    break
                failures += 1
                why = without_tokens(str(result.get("description") or "no reason given"))
                log.warning("Telegram refused long polling (%s): %s", code, why)
                if code == 409:
                    conflicts += 1
                    if conflicts == CONFLICTS_BEFORE_WARNING:
                        self._on_conflict(IN_USE_ELSEWHERE)
                parameters = result.get("parameters")
                retry = parameters.get("retry_after") if isinstance(parameters, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                await self._pause(
                    float(retry) if isinstance(retry, int) else min(60.0, 2.0 ** min(failures, 6))
                )
                continue
            failures = 0
            if conflicts >= CONFLICTS_BEFORE_WARNING:
                self._on_conflict(None)
            conflicts = 0
            found = result.get("result")
            updates: list[Any] = found if isinstance(found, list) else []  # pyright: ignore[reportUnknownVariableType]
            for update in updates:
                if self._stopping:
                    break
                if not isinstance(update, dict):
                    continue
                checked: dict[str, Any] = update  # pyright: ignore[reportUnknownVariableType]
                update_id = checked.get("update_id")
                if not isinstance(update_id, int):
                    continue
                offset = max(offset or 0, update_id + 1)
                try:
                    await self._on_update(checked)
                except Exception:
                    log.exception("The Telegram bot couldn't handle an update")
