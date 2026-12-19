"""Watches on the app's timer: each tick checks the Active watches that are due (each every 30
minutes, and at once after it is approved or resumed), with no model, and fires what is new.

The checks run in the app, through the MCP connections and GitHub it holds the tokens for, so
they and "tell me" notices keep working while the agent is down (ADR-0002); a Task an "ask"
watch starts then queues until the agent is back, like any other (`qbot.tasks.service`).
"""

import sqlite3

from qbot.surfaces import places
from qbot.tasks import external_reads
from qbot.time_zone import owner_time_zone
from qbot.timer import TimerContext, TimerJob
from qbot.watches import checks, service
from qbot.watches.service import Firing, Watch


def _answers_on(
    db: sqlite3.Connection, thread: str | None, task_id: str, ctx: TimerContext
) -> None:
    """A firing of a watch asked for on Slack or Telegram answers where it was asked."""
    if thread is None:
        return
    surface, _, place = thread.partition(":")
    if surface == "slack" and place:
        places.record_task(db, "slack", task_id, place, ctx.clock())
    elif surface == "telegram" and place.lstrip("-").isdigit():
        from qbot.telegram import store as telegram

        # Like a Schedule's run: no "working on it" message, just the answer when it ends.
        telegram.add_task(db, task_id, int(place), "schedule", ctx.clock())


async def _fire(ctx: TimerContext, watch: Watch, firing: Firing) -> None:
    def then(db: sqlite3.Connection, task_id: str) -> None:
        service.fired(db, watch.number, task_id, firing, ctx.clock())
        if firing.answer is not None and firing.title is not None:
            # The notice quotes someone's mail, notification or event title.
            external_reads.mark(db, task_id, f"Watch #{watch.number}", ctx.clock())
        _answers_on(db, watch.thread, task_id, ctx)

    if firing.answer is not None:
        await ctx.tasks.tell(firing.text, firing.answer, then=then)
    else:
        await ctx.tasks.start(firing.text, then=then, origin="watch")


async def check_due(ctx: TimerContext) -> None:
    with ctx.database.read() as db:
        due = service.due(db, ctx.clock())
    if not due:
        return
    sources = checks.AppSources(ctx.state)
    outcomes = await checks.check(sources, [w.source for w in due], ctx.clock())
    zone = owner_time_zone()
    for watch, outcome in zip(due, outcomes, strict=True):
        async with ctx.database.transaction() as db:
            firings = service.checked(db, watch.number, outcome, ctx.clock(), zone)
        for firing in firings:
            await _fire(ctx, watch, firing)


jobs = [TimerJob(name="watches", run=check_due)]
