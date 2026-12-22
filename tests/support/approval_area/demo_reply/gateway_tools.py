"""A Proposal kind the Owner may edit before approving, with a second approve button (qbot#55),
as an area writes one: a pretend reply whose `text` the Owner may change, and that is either sent
or kept as a draft. `REPLIES` records each run: the button, who to, the text it ran with, and the
agent's own text."""

from dataclasses import dataclass
from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import (
    Choice,
    Editable,
    GatewayTool,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolResult,
)

REPLY_CAP = 200


@dataclass(frozen=True)
class Ran:
    choice: Choice
    to: str
    text: str
    agent_text: str | None
    edited: bool


REPLIES: list[Ran] = []


class DraftReply(ToolInput):
    to: Annotated[str, Field(min_length=1, max_length=40)]
    text: Annotated[str, Field(min_length=1, max_length=REPLY_CAP)]


def _describe(_: ToolContext, args: DraftReply) -> ProposalText:
    # The text itself is the editable field's: the Inbox shows it in its own box.
    return ProposalText(title=f"Reply to {args.to}", detail=f"To: {args.to}")


def _reply(ctx: ToolContext, args: DraftReply) -> ToolResult:
    approved = ctx.approved
    assert approved is not None
    REPLIES.append(
        Ran(
            choice=approved.choice,
            to=args.to,
            text=args.text,
            agent_text=approved.agent_text,
            edited=approved.edited,
        )
    )
    done = "Sent" if approved.choice == "approve" else "Saved a draft of"
    return ToolResult(text=f"{done} the reply to {args.to}: {args.text}")


tools = [
    GatewayTool(
        name="draft_reply",
        description="Draft a reply for the Owner, who may edit it, then send it or keep a draft.",
        step="Drafting a reply",
        input=DraftReply,
        run=_reply,
        max_calls_per_task=3,
        proposal=ProposalKind(
            id="demo_reply",
            label="Reply",
            describe=_describe,
            approve="Send",
            second="Save as draft",
            editable=Editable(field="text", label="Message"),
        ),
    )
]
