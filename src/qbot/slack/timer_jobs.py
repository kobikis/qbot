"""qbot's Slack app on the timer: each tick sends whatever is due there (a Schedule's run that
answered, a Proposal decided on the web), so nothing waits for the next message."""

from qbot.slack.service import SlackService
from qbot.timer import TimerContext, TimerJob


async def deliver(ctx: TimerContext) -> None:
    slack: SlackService | None = getattr(ctx.state, "slack", None)
    if slack is not None:
        await slack.deliver()


jobs = [TimerJob(name="slack", run=deliver)]
