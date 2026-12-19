"""The app's timer (decision Q24): it runs every area's timer jobs on the app's clock, in the app,
with no model. Schedules start their due runs here; Watches (#19) check their sources here.

**To add a job** (an area such as watches), write `src/qbot/<area>/timer_jobs.py`:

    async def _check(ctx: TimerContext) -> None:
        async with ctx.database.transaction() as db:
            ...                                   # what's due, by ctx.clock() (see qbot.db)
        await ctx.tasks.start("…")                # a Task, if the job starts one

    jobs = [TimerJob(name="watches", run=_check, every=timedelta(minutes=30))]

`discover_jobs()` finds every area's `jobs` list; nothing shared is edited. Each tick (every
`QBOT_TIMER_SECONDS`, 10 by default, and once as the app starts) runs each job whose `every`
has passed on the app's clock since it last ran (a job with no `every` runs every tick), one
after another. A job that raises is logged and the others still run. Ticks never overlap, so a
job needn't guard against itself. Tests call `await timer.tick()` with a `FakeClock` instead of
waiting (`client.portal.call(app.state.timer.tick)`).

`TimerContext.state` is the app's `app.state`, where an area keeps its own pieces (a fake mail
counter in tests, say).
"""

import asyncio
import importlib
import logging
import os
import pkgutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib.util import find_spec
from types import ModuleType
from typing import TYPE_CHECKING, Any

from qbot.db import Database
from qbot.deps import Clock

if TYPE_CHECKING:
    from qbot.tasks.service import TaskService

log = logging.getLogger("qbot.timer")

DEFAULT_INTERVAL = 10.0


def timer_interval(env: Mapping[str, str] | None = None) -> float:
    """QBOT_TIMER_SECONDS (10): how often the timer ticks."""
    value = (os.environ if env is None else env).get("QBOT_TIMER_SECONDS")
    return float(value) if value else DEFAULT_INTERVAL


@dataclass(frozen=True)
class TimerContext:
    database: Database
    clock: Clock
    tasks: TaskService
    state: Any


@dataclass(frozen=True)
class TimerJob:
    name: str
    run: Callable[[TimerContext], Awaitable[None]]
    every: timedelta = timedelta(0)


class Timer:
    def __init__(self, jobs: list[TimerJob], context: TimerContext, *, interval: float) -> None:
        self._jobs = jobs
        self._context = context
        self._interval = interval
        self._last: dict[str, datetime] = {}
        self._lock = asyncio.Lock()
        self._loop: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._loop is not None and not self._loop.done()

    async def tick(self) -> None:
        """Runs each job that is due now, one after another."""
        async with self._lock:
            for job in self._jobs:
                now = self._context.clock()
                last = self._last.get(job.name)
                if last is not None and now - last < job.every:
                    continue
                self._last[job.name] = now
                try:
                    await job.run(self._context)
                except Exception:
                    log.exception("Timer job %s failed", job.name)

    def start(self) -> None:
        """Ticks now, then every `interval` seconds, until `stop`. Call it on the event loop."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        if self._loop is not None:
            self._loop.cancel()
            await asyncio.gather(self._loop, return_exceptions=True)
            self._loop = None

    async def _run(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(self._interval)


def _area_modules(package: ModuleType) -> list[str]:
    names: list[str] = []
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        name = f"{package.__name__}.{module.name}.timer_jobs"
        if module.ispkg and find_spec(name) is not None:
            names.append(name)
    return names


def discover_jobs(package: ModuleType | None = None) -> list[TimerJob]:
    """Every area's `timer_jobs.jobs`, under `package` (qbot by default)."""
    if package is None:
        import qbot

        package = qbot
    found: list[TimerJob] = []
    for name in _area_modules(package):
        jobs: object = getattr(importlib.import_module(name), "jobs", [])
        if not isinstance(jobs, list) or not all(
            isinstance(job, TimerJob)
            for job in jobs  # pyright: ignore[reportUnknownVariableType]
        ):
            raise TypeError(f"{name}.jobs must be a list of TimerJob.")
        found.extend(jobs)  # pyright: ignore[reportUnknownArgumentType]
    return found
