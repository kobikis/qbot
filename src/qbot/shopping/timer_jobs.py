"""Keeps the chains' prices fresh (qbot#49): every half hour, each chain whose file is a day old
is fetched again. Nothing is fetched until the Owner turns grocery prices on."""

from qbot.shopping.service import CHECK_EVERY, Shopping
from qbot.timer import TimerContext, TimerJob


async def _refresh(ctx: TimerContext) -> None:
    shopping: Shopping = ctx.state.shopping
    await shopping.refresh()


jobs = [TimerJob(name="grocery-prices", run=_refresh, every=CHECK_EVERY)]
