"""`propose_reply`: the agent drafts a Reply to one email thread (qbot#58), a Proposal kind.

The Inbox shows the thread, who it goes to, its subject and what it answers, with the body in a
text box the Owner may edit; Telegram and Slack show the body as it is, with Send, Save as draft
and Edit… (which opens it in the web Inbox). Send calls the Gmail connection's `reply`, Save as
draft its `create_draft`, with the body the Owner left there (`ctx.approved`), never the agent's
draft when the Owner changed it.

- **Never closed by a private read**: it is a Proposal, so the Owner sees every call
  (`qbot.gateway.private_reads`); the Task that read the thread may propose one. It is outbound to
  Gmail all the same (it sends what it is given there).
- **Refused in words** while it is proposed (`NotProposable`) when Gmail isn't connected, or its
  `reply` or `create_draft` is Off: nothing waits in the Inbox.
- **A Gmail call that fails** is a line under the answer, the model's result and the log, and the
  Reply isn't counted as sent. It is never retried: a Task resumed after it ran finds its
  approval used, so a Reply is sent at most once.
"""

import logging
from typing import Annotated, cast

from pydantic import Field

from qbot.gateway.tools import (
    Editable,
    GatewayTool,
    NotProposable,
    Outbound,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from qbot.mcp.client import CallResult, McpFailure
from qbot.replies import gmail
from qbot.tasks.events import one_line

log = logging.getLogger("qbot.replies")

BODY_LIMIT = 10_000
ANSWERING_LIMIT = 2_000
# One line of a header: no control characters, so no line breaks to add headers with.
ONE_LINE = r"^[^\x00-\x1f\x7f]+$"
THREAD_ID = r"^[A-Za-z0-9_.:-]+$"

DESCRIPTION = (
    "Draft a Reply to one Gmail thread for the Owner. It waits in the Inbox, where the Owner may "
    "rewrite the body, then chooses Send (it is sent through Gmail) or Save as draft (it is kept "
    "in Gmail as a draft). Read the thread first, and give its thread id, who the reply goes to "
    "(the To header: addresses separated by commas), the subject, and in `answering` what the "
    f"message you answer says (its sender and the gist, at most {ANSWERING_LIMIT:,} characters). "
    f"Write the body as the Owner would, in plain text, at most {BODY_LIMIT:,} characters. Only "
    "draft replies to mail that needs the Owner: never to newsletters, notifications or anything "
    "the Owner's Facts say not to answer."
)
NOT_CONNECTED = (
    "Gmail isn't connected, so qbot can't send a Reply: the Owner connects Gmail in Settings → "
    "Connections. Answer without proposing one."
)
TOOL_OFF = (
    "Gmail's {tools} must be at Ask or On for qbot to send a Reply, and {off} is Off or waits "
    "for the Owner's review in Settings → Connections. Answer without proposing one."
)
UNAVAILABLE = (
    "Gmail's {tool} isn't available now: Gmail isn't connected, {tool} is Off, or it changed "
    "since you reviewed it (Settings → Connections)"
)


class ProposeReply(ToolInput):
    thread_id: Annotated[str, Field(min_length=1, max_length=200, pattern=THREAD_ID)]
    to: Annotated[str, Field(min_length=3, max_length=500, pattern=ONE_LINE)]
    subject: Annotated[str, Field(min_length=1, max_length=300, pattern=ONE_LINE)]
    answering: Annotated[str, Field(min_length=1, max_length=ANSWERING_LIMIT)]
    body: Annotated[str, Field(min_length=1, max_length=BODY_LIMIT)]


def _connections(ctx: ToolContext) -> gmail.Connections | None:
    return cast(gmail.Connections | None, getattr(ctx.state, "mcp", None))


def _describe(ctx: ToolContext, args: ProposeReply) -> ProposalText:
    connections = _connections(ctx)
    found = {
        tool: "not-connected"
        if connections is None
        else connections.approvable(gmail.GMAIL_HOST, tool)
        for tool in gmail.TOOLS
    }
    if all(state == "not-connected" for state in found.values()):
        raise NotProposable(NOT_CONNECTED)
    off = [tool for tool, state in found.items() if state != "yes"]
    if off:
        raise NotProposable(TOOL_OFF.format(tools=" and ".join(gmail.TOOLS), off=" and ".join(off)))
    # The body is the editable field's: the Inbox shows it in its own box.
    return ProposalText(
        title=f"Reply to {args.to}: {args.subject}",
        detail=(
            f"Thread: {args.thread_id}\nTo: {args.to}\nSubject: {args.subject}\n\n"
            f"Answering:\n{args.answering}"
        ),
    )


def _failed(
    ctx: ToolContext, args: ProposeReply, sending: bool, owner_words: str, model_words: str
) -> ToolResult:
    tool = gmail.SEND_TOOL if sending else gmail.DRAFT_TOOL
    log.warning("Task %s: Gmail's %s failed: %s", ctx.task_id, tool, owner_words)
    what = "send your reply" if sending else "save your reply as a draft"
    ctx.add_answer_line(f"Couldn't {what} to {one_line(args.to, 100)}: {owner_words}")
    not_done = "sent" if sending else "saved as a draft"
    return ToolResult(
        text=(
            f"The reply to {args.to} was not {not_done}: {model_words}. Say in your answer that "
            "it failed; don't call propose_reply for it again in this Task."
        )
    )


async def _reply(ctx: ToolContext, args: ProposeReply) -> ToolResult:
    approved = ctx.approved
    if approved is None:  # The gateway runs a Proposal kind only once it is approved.
        raise ToolRefused("A Reply is sent only once the Owner approves it in the Inbox.")
    sending = approved.choice == "approve"
    tool = gmail.SEND_TOOL if sending else gmail.DRAFT_TOOL
    connections = _connections(ctx)
    sent: CallResult | None = None
    try:
        if connections is not None:
            sent = await connections.call_approved(
                gmail.GMAIL_HOST,
                tool,
                gmail.arguments(
                    thread_id=args.thread_id, to=args.to, subject=args.subject, body=args.body
                ),
            )
    except McpFailure as failure:
        return _failed(ctx, args, sending, failure.words, failure.words)
    if sent is None:
        words = UNAVAILABLE.format(tool=tool)
        return _failed(ctx, args, sending, words, words)
    if sent.is_error:
        # Gmail's own words are for the Owner; the model only learns that Gmail refused it.
        return _failed(
            ctx, args, sending, f"Gmail said: {one_line(sent.text, 200)}", "Gmail refused it"
        )
    to, subject = one_line(args.to, 100), one_line(args.subject, 100)
    if sending:
        ctx.add_answer_line(f"Sent your reply to {to}: {subject}")
        edited = " The Owner edited it before sending." if approved.edited else ""
        return ToolResult(text=f"Sent the reply to {args.to}.{edited}")
    ctx.add_answer_line(f"Saved your reply to {to} as a draft in Gmail: {subject}")
    return ToolResult(text=f"Saved the reply to {args.to} as a draft in Gmail; it isn't sent.")


tools = [
    GatewayTool(
        name="propose_reply",
        description=DESCRIPTION,
        step="Drafting a reply",
        input=ProposeReply,
        run=_reply,
        max_calls_per_task=10,
        proposal=ProposalKind(
            id="reply",
            label="Reply",
            describe=_describe,
            approve="Send",
            second="Save as draft",
            editable=Editable(field="body", label="Body"),
        ),
        outbound=Outbound(name="Gmail", operator=gmail.GMAIL_OPERATOR),
    )
]
