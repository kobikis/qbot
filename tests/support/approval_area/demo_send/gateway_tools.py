"""A gateway tool marked for approval, as an area writes one (see qbot.gateway.tools): sending a
pretend message. It only runs once the Owner approves its Proposal; `SENT` records each run."""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import (
    GatewayTool,
    NotProposable,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolResult,
)

SENT: list[str] = []


class SendMessage(ToolInput):
    to: Annotated[str, Field(min_length=1, max_length=40)]
    text: Annotated[str, Field(min_length=1, max_length=500)]


def _describe(_: ToolContext, args: SendMessage) -> ProposalText:
    if args.to == "nobody":
        raise NotProposable("There's nobody to send it to.")
    return ProposalText(title=f"Send a message to {args.to}", detail=args.text)


def _send(ctx: ToolContext, args: SendMessage) -> ToolResult:
    SENT.append(f"{args.to}: {args.text}")
    ctx.add_answer_line(f"Sent 1 message to {args.to}.")
    return ToolResult(text=f"Sent to {args.to}.")


tools = [
    GatewayTool(
        name="send_message",
        description="Send a message for the Owner. The Owner approves each one first.",
        step="Proposing a message",
        input=SendMessage,
        run=_send,
        max_calls_per_task=3,
        proposal=ProposalKind(id="message", label="Message", describe=_describe),
    )
]
