"""Timer jobs as an area writes them (see qbot.timer): one every tick, one every 30 minutes,
and one that fails."""

from datetime import timedelta

from qbot.timer import TimerContext, TimerJob

runs: list[str] = []


async def _every_tick(ctx: TimerContext) -> None:
    runs.append(f"tick {ctx.clock():%H:%M}")


async def _half_hourly(ctx: TimerContext) -> None:
    runs.append(f"check {ctx.clock():%H:%M}")


async def _broken(_: TimerContext) -> None:
    raise RuntimeError("boom")


jobs = [
    TimerJob(name="broken", run=_broken),
    TimerJob(name="every-tick", run=_every_tick),
    TimerJob(name="half-hourly", run=_half_hourly, every=timedelta(minutes=30)),
]
