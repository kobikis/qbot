"""On each tick of the app's timer, the bot sends what it hasn't shown yet: Schedule runs made on
Telegram, Proposals waiting in the Inbox, Skill offers (`TelegramBot.sweep`)."""

from qbot.telegram.service import TelegramService
from qbot.timer import TimerContext, TimerJob


async def _sweep(ctx: TimerContext) -> None:
    telegram: TelegramService | None = getattr(ctx.state, "telegram", None)
    if telegram is not None:
        await telegram.sweep()


jobs = [TimerJob(name="telegram", run=_sweep)]
