"""Schedules on the app's timer: each tick starts the runs that are due, as ordinary Tasks."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from qbot.schedules import service
from qbot.schedules.rules import SkipCheck
from qbot.timer import TimerContext, TimerJob

log = logging.getLogger("qbot.schedules")

type UnreadMailCounter = Callable[[str | None, str | None], Awaitable[int]]
"""Counts the Owner's unread mail from a sender and/or matching words: the skip check. The app
keeps one at `app.state.unread_mail` once Gmail is connected through MCP; until then, and when a
count fails, the run goes ahead, so nothing is missed."""


async def _counts_nothing(ctx: TimerContext, check: SkipCheck) -> bool:
    counter: UnreadMailCounter | None = getattr(ctx.state, "unread_mail", None)
    if counter is None:
        return False
    try:
        return await counter(check.sender, check.matching) == 0
    except Exception:
        log.exception("Couldn't count unread mail for a Schedule's skip check; the run goes ahead")
        return False


def _take_due(ctx: TimerContext) -> list[service.DueRun]:
    with ctx.database.connect() as db:
        return service.take_due(db, ctx.clock())


def _skipped(ctx: TimerContext, run: service.DueRun, check: SkipCheck) -> None:
    with ctx.database.connect() as db:
        if service.exists(db, run.number):
            service.record_skipped(db, run, service.skip_reason(check))


def _exists(ctx: TimerContext, number: int) -> bool:
    with ctx.database.connect() as db:
        return service.exists(db, number)


async def run_due(ctx: TimerContext) -> None:
    # The database work runs in a worker thread, so a write waiting on SQLite's lock never
    # holds up the event loop.
    due = await asyncio.to_thread(_take_due, ctx)
    for run in due:
        if run.skip_if is not None and await _counts_nothing(ctx, run.skip_if):
            await asyncio.to_thread(_skipped, ctx, run, run.skip_if)
            continue
        if not await asyncio.to_thread(_exists, ctx, run.number):
            continue
        # From the start to the record, nothing awaits: the run's Task can't start working (and
        # call track_value, or read its prompt) before the app knows which Schedule it is of.
        task = ctx.tasks.start(run.text)
        with ctx.database.connect() as db:
            service.record_ran(db, run, task.id)


jobs = [TimerJob(name="schedules", run=run_due)]
