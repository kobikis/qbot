"""The Browser in the app (`app.state.browser`, ADR-0007): one fresh browser per Task, driven
through the seam (`qbot.browser.driver`), never in the app's process.

- **One Task, one browser, one tab.** A Task's first `open_page` starts its browser; every later
  call of that Task uses the same tab. No other Task ever reaches it, so nothing (cookies, cache,
  storage) carries over.
- **Discarded** when the Task ends (done or failed: `TaskService.watch`), after `idle_seconds`
  without a call (a Task waiting days in the Inbox holds no browser meanwhile), and when the app
  stops. A Task whose browser was discarded or lost is told so, and opens the page again.
- **One call at a time** per Task (Subagents may call side by side), each given `load_seconds`
  for its page to load; past that and a grace, the browser is taken as stuck and discarded.
"""

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from qbot.browser.driver import BrowserDriver, BrowserSession, Page, PageLost, PageTimedOut
from qbot.browser.snapshot import render

log = logging.getLogger("qbot.browser")

LOAD_SECONDS = 20.0
IDLE_SECONDS = 600.0
# Past a call's own load time, how long the app waits before it takes the browser as stuck.
GRACE_SECONDS = 10.0
REAP_EVERY = 60.0
# How long the app, stopping, waits for Browser calls under way to end.
STOP_SECONDS = 5.0


class TaskFollower(Protocol):
    """What the Browser needs of `TaskService`: to follow a Task until it ends."""

    def watch(self, task_id: str, *, through_waiting: bool = False) -> AsyncIterator[Any]: ...


@dataclass(frozen=True)
class Shown:
    """A page and its whole text, as the model is shown it a window at a time."""

    page: Page
    text: str


@dataclass
class _Tab:
    session: BrowserSession
    used: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    shown: Shown | None = None


class NoPage(Exception):
    """The Task has no browser open: it never opened a page, or its browser was discarded."""


class Browser:
    def __init__(
        self,
        driver: BrowserDriver,
        *,
        load_seconds: float = LOAD_SECONDS,
        idle_seconds: float = IDLE_SECONDS,
        grace_seconds: float = GRACE_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.driver = driver
        self.load_seconds = load_seconds
        self.idle_seconds = idle_seconds
        self.grace_seconds = grace_seconds
        self._monotonic = monotonic
        self._tabs: dict[str, _Tab] = {}
        # Browser calls under way, by Task and tool-call id: a resumed Task's replay of one waits
        # for it (`qbot.browser.gateway_tools`).
        self.in_flight: dict[tuple[str, str], asyncio.Task[Any]] = {}
        self._starting: dict[str, asyncio.Lock] = {}
        self._jobs: set[asyncio.Task[None]] = set()
        self._reaper: asyncio.Task[None] | None = None
        self._tasks: TaskFollower | None = None

    def follow(self, tasks: TaskFollower) -> None:
        """Discard each Task's browser when the Task ends (the app passes its `TaskService`)."""
        self._tasks = tasks

    def has_tab(self, task_id: str) -> bool:
        return task_id in self._tabs

    async def open_page(self, task_id: str, url: str) -> Shown:
        """Loads `url` in the Task's tab, starting its browser if it has none."""
        tab = await self._tab(task_id, start=True)
        return await self._act(
            task_id, tab, lambda s: s.goto(url, timeout=self.load_seconds), load=True
        )

    async def read_page(self, task_id: str) -> Shown:
        """The Task's page as it is now, freshly numbered. Raises `NoPage`."""
        tab = await self._tab(task_id, start=False)
        return await self._act(task_id, tab, lambda s: s.snapshot(), load=False)

    def last(self, task_id: str) -> Shown | None:
        """The Task's last snapshot, to read on in; None if it has none."""
        tab = self._tabs.get(task_id)
        return None if tab is None else tab.shown

    async def act(
        self, task_id: str, step: Callable[[BrowserSession], Awaitable[Page]], *, load: bool
    ) -> Shown:
        """Runs `step` on the Task's tab (a click, a fill…) and keeps the page it leaves. Raises
        `NoPage`."""
        tab = await self._tab(task_id, start=False)
        return await self._act(task_id, tab, step, load=load)

    async def discard(self, task_id: str) -> None:
        tab = self._tabs.pop(task_id, None)
        self._starting.pop(task_id, None)
        if tab is not None:
            await _close(tab.session)

    async def aclose(self) -> None:
        jobs = [*self._jobs, *([self._reaper] if self._reaper is not None else [])]
        for job in jobs:
            job.cancel()
        loop = asyncio.get_running_loop()
        await asyncio.gather(*[j for j in jobs if j.get_loop() is loop], return_exceptions=True)
        for task_id in list(self._tabs):
            await self.discard(task_id)
        # Calls under way end with their browsers (lost), and are recorded so; one that still
        # hangs is given up on.
        under_way = [job for job in self.in_flight.values() if job.get_loop() is loop]
        if under_way:
            _, hanging = await asyncio.wait(under_way, timeout=STOP_SECONDS)
            for job in hanging:
                job.cancel()
            await asyncio.gather(*hanging, return_exceptions=True)
        await self.driver.aclose()

    async def _tab(self, task_id: str, *, start: bool) -> _Tab:
        tab = self._tabs.get(task_id)
        if tab is not None or not start:
            if tab is None:
                raise NoPage(task_id)
            return tab
        lock = self._starting.setdefault(task_id, asyncio.Lock())
        async with lock:
            tab = self._tabs.get(task_id)
            if tab is None:
                session = await self.driver.start(task_id)
                tab = self._tabs[task_id] = _Tab(session=session, used=self._monotonic())
                self._watch_end(task_id)
                self._reap_soon()
        return tab

    async def _act(
        self,
        task_id: str,
        tab: _Tab,
        step: Callable[[BrowserSession], Awaitable[Page]],
        *,
        load: bool,
    ) -> Shown:
        async with tab.lock:
            if self._tabs.get(task_id) is not tab:
                raise NoPage(task_id)  # Discarded while this call waited.
            tab.used = self._monotonic()
            limit = (self.load_seconds if load else 0.0) + self.grace_seconds
            try:
                async with asyncio.timeout(limit):
                    page = await step(tab.session)
            except TimeoutError:
                # The browser didn't answer at all: taken as stuck, and discarded.
                log.warning("Task %s: its browser didn't answer in %ss", task_id, limit)
                await self.discard(task_id)
                raise PageTimedOut from None
            except PageLost:
                await self.discard(task_id)
                raise
            finally:
                tab.used = self._monotonic()
            tab.shown = Shown(page=page, text=render(page))
            return tab.shown

    def _watch_end(self, task_id: str) -> None:
        if self._tasks is None:
            return
        tasks = self._tasks

        async def discard_when_ended() -> None:
            followed = False
            async for _ in tasks.watch(task_id, through_waiting=True):
                followed = True
            if followed:  # Not a Task the app knows (a test's own call): left to the idle reap.
                await self.discard(task_id)

        job = asyncio.get_running_loop().create_task(discard_when_ended())
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    def _reap_soon(self) -> None:
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.get_running_loop().create_task(self._reap())

    async def _reap(self) -> None:
        while self._tabs:
            await asyncio.sleep(min(REAP_EVERY, self.idle_seconds))
            await self.reap_idle()

    async def reap_idle(self) -> None:
        """Discards every browser no call has used for `idle_seconds`."""
        now = self._monotonic()
        for task_id, tab in list(self._tabs.items()):
            if not tab.lock.locked() and now - tab.used >= self.idle_seconds:
                await self.discard(task_id)


async def _close(session: BrowserSession) -> None:
    with contextlib.suppress(Exception):
        await session.close()


def browser_from_env() -> BrowserDriver:
    """The service's driver: a container per Task, the proxy on `QBOT_BROWSER_PROXY_PORT`
    (3181) on the Mac's loopback. Nothing starts until a Task opens a page."""
    from qbot.browser.container import DockerBrowserDriver
    from qbot.browser.proxy import DEFAULT_PROXY_PORT

    port = os.environ.get("QBOT_BROWSER_PROXY_PORT")
    return DockerBrowserDriver(proxy_port=int(port) if port else DEFAULT_PROXY_PORT)
