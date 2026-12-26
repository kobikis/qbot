"""Gateway tools marked for approval that fail while `FAILS[name]` says so: one `async def`, one
`def`, each callable once per Task. `SENT` records each run that worked. `slow_send` sends, then
never returns the first time: whoever calls it gives up."""

import asyncio
from collections import Counter
from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import (
    GatewayTool,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolRefused,
    ToolResult,
)

SENT: list[str] = []
FAILS = Counter[str]()


class Send(ToolInput):
    to: Annotated[str, Field(min_length=1, max_length=40)]


def _describe(_: ToolContext, args: Send) -> ProposalText:
    return ProposalText(title=f"Send to {args.to}", detail="")


def _send(name: str, args: Send) -> ToolResult:
    if FAILS[name] > 0:
        FAILS[name] -= 1
        raise ToolRefused("The post office is closed.")
    SENT.append(f"{name}: {args.to}")
    return ToolResult(text=f"Sent to {args.to}.")


async def _send_async(_: ToolContext, args: Send) -> ToolResult:
    return _send("flaky_send_async", args)


def _send_sync(_: ToolContext, args: Send) -> ToolResult:
    return _send("flaky_send_sync", args)


async def _slow_send(_: ToolContext, args: Send) -> ToolResult:
    SENT.append(f"slow_send: {args.to}")
    if len(SENT) == 1:
        await asyncio.Event().wait()
    return ToolResult(text=f"Sent to {args.to}.")


tools = [
    *(
        GatewayTool(
            name=name,
            description="Send something for the Owner. The Owner approves each one first.",
            step="Sending",
            input=Send,
            run=run,
            max_calls_per_task=1,
            proposal=ProposalKind(id="flaky", label="Flaky", describe=_describe),
        )
        for name, run in (("flaky_send_async", _send_async), ("flaky_send_sync", _send_sync))
    ),
    GatewayTool(
        name="slow_send",
        description="Send something slowly. The Owner approves each one first.",
        step="Sending",
        input=Send,
        run=_slow_send,
        max_calls_per_task=5,
        proposal=ProposalKind(id="flaky", label="Flaky", describe=_describe),
    ),
]
