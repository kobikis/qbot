"""Schedules on the app's timer: each tick starts the runs that are due, as ordinary Tasks."""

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


async def run_due(ctx: TimerContext) -> None:
    with ctx.database.connect() as db:
        due = service.take_due(db, ctx.clock())
    for run in due:
        if run.skip_if is not None and await _counts_nothing(ctx, run.skip_if):
            with ctx.database.connect() as db:
                if service.exists(db, run.number):
                    service.record_skipped(db, run, service.skip_reason(run.skip_if))
            continue
        # From here to the record, nothing awaits: the run's Task can't start working (and call
        # track_value, or read its prompt) before the app knows which Schedule it belongs to.
        with ctx.database.connect() as db:
            still_there = service.exists(db, run.number)
        if not still_there:
            continue
        task = ctx.tasks.start(run.text)
        with ctx.database.connect() as db:
            service.record_ran(db, run, task.id)


jobs = [TimerJob(name="schedules", run=run_due)]
