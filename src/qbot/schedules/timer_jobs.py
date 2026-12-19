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
    async with ctx.database.transaction() as db:
        due = service.take_due(db, ctx.clock())
    for run in due:
        if run.skip_if is not None and await _counts_nothing(ctx, run.skip_if):
            async with ctx.database.transaction() as db:
                if service.exists(db, run.number):
                    service.record_skipped(db, run, service.skip_reason(run.skip_if))
            continue
        with ctx.database.read() as db:
            still_there = service.exists(db, run.number)
        if not still_there:
            continue
        # Recorded with the Task, before its run begins: it calls track_value and reads its
        # prompt knowing which Schedule it is a run of.
        await ctx.tasks.start(
            run.text, then=lambda db, task_id, run=run: service.record_ran(db, run, task_id)
        )


jobs = [TimerJob(name="schedules", run=run_due)]
