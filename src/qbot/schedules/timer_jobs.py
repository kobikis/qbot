"""Schedules on the app's timer: each tick starts the runs that are due, as ordinary Tasks. A run
that starts replaces the Schedule's earlier runs still waiting for the Owner's approval (qbot#44):
they end, and what they asked is rejected, so stale work never runs late or piles up."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from qbot.schedules import service
from qbot.schedules.rules import SkipCheck
from qbot.timer import TimerContext, TimerJob
from qbot.watches.checks import AppSources

log = logging.getLogger("qbot.schedules")

type UnreadMailCounter = Callable[[str | None, str | None], Awaitable[int]]
"""Counts the Owner's unread mail from a sender and/or matching words: the skip check. It is
Gmail's `search_threads` through the Owner's MCP connection (`gmail_unread`), unless a test puts
another at `app.state.unread_mail`. Not connected, or when a count fails, the run goes ahead, so
nothing is missed."""


def gmail_query(sender: str | None, matching: str | None) -> str:
    """The skip check's Gmail search, written by qbot, never by a model (software-factory's
    `gmailSearchArguments`)."""
    parts = ["is:unread"]
    if sender and (cleaned := sender.replace("(", " ").replace(")", " ").strip()):
        parts.append(f"from:({cleaned})")
    if matching and matching.strip():
        parts.append(matching.strip())
    return " ".join(parts)


def gmail_unread(state: Any) -> UnreadMailCounter:
    """The real count: the unread threads Gmail finds (at most a page), through `read_on`."""

    async def count(sender: str | None, matching: str | None) -> int:
        return len(await AppSources(state).mail(gmail_query(sender, matching)))

    return count


async def _counts_nothing(ctx: TimerContext, check: SkipCheck) -> bool:
    counter: UnreadMailCounter = getattr(ctx.state, "unread_mail", None) or gmail_unread(ctx.state)
    try:
        return await counter(check.sender, check.matching) == 0
    except Exception:
        log.exception("Couldn't count unread mail for a Schedule's skip check; the run goes ahead")
        return False


async def run_due(ctx: TimerContext) -> None:
    async with ctx.database.transaction() as db:
        service.propose_waiting(db, ctx.clock())
        due = service.take_due(db, ctx.clock())
    for run in due:
        if run.skip_if is not None and await _counts_nothing(ctx, run.skip_if):
            async with ctx.database.transaction() as db:
                if service.exists(db, run.number):
                    service.record_skipped(db, run, service.skip_reason(run.skip_if))
            continue
        with ctx.database.read() as db:
            still_there = service.exists(db, run.number)
            waiting = service.waiting_runs(db, run.number) if still_there else []
        if not still_there:
            continue
        for task_id in waiting:
            await ctx.tasks.end_waiting(task_id, service.replaced_words(run.number))
        # Recorded with the Task, before its run begins: it calls track_value and reads its
        # prompt knowing which Schedule it is a run of.
        await ctx.tasks.start(
            run.text,
            then=lambda db, task_id, run=run: service.record_ran(db, run, task_id),
            origin="schedule",
            model=run.model,
        )


jobs = [TimerJob(name="schedules", run=run_due)]
