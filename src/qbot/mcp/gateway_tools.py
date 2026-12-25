"""`confirm_action`: the Owner answers what an MCP server asks before it makes a call (qbot#121).

Gmail asks a person to confirm mail to anyone else. When a server answers a call that way, the app
keeps its question (`qbot.mcp.confirmations`) and hands the model an id. The model calls this tool
with it, the run pauses (`interrupt_on`), and the Owner sees the server's own words and choices.

- **The model neither words nor answers it.** Its input is the id alone. What the Owner sees and
  the call that is made come from what the app kept, and the answer is the Owner's tap.
- **Only a tap answers it**, never a message in the chat (`ProposalKind.choices_only`).
- **Each question is put to the Owner once**, and their answer is sent once.
"""

import json
from typing import Annotated, Protocol, cast

from pydantic import Field

from qbot.gateway.tools import (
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
from qbot.mcp import confirmations, mail
from qbot.mcp.confirming import LABEL_LIMIT

TOOL = "confirm_action"
DESCRIPTION = (
    "Put an MCP server's own confirmation question to the Owner. Call it only when a tool's result "
    "says the server asks the Owner to confirm, with the id that result gives. The Owner sees the "
    "server's question and picks an answer, and the call is then made with it. You can't answer "
    "for the Owner."
)
NO_SUCH = "There's no such question waiting in this Task. Use the id the tool's result gave you."
ASKED = "The Owner was already asked this. Don't ask again: say in your answer what came of it."
NO_MCP = "qbot has no MCP connections now."


class Confirming(Protocol):
    """What this needs of `qbot.mcp.service.McpConnections` (`app.state.mcp`)."""

    def host_of(self, name: str) -> str: ...

    def confirmable(self, asked: confirmations.Confirmation) -> str | None: ...

    async def confirm(
        self, ctx: ToolContext, asked: confirmations.Confirmation, label: str
    ) -> ToolResult: ...


class ConfirmAction(ToolInput):
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


def _service(ctx: ToolContext) -> Confirming | None:
    return cast(Confirming | None, getattr(ctx.state, "mcp", None))


def _describe(ctx: ToolContext, args: ConfirmAction) -> ProposalText:
    asked = confirmations.get(ctx.db, args.id, ctx.task_id)
    if asked is None:
        raise NotProposable(NO_SUCH)
    before = ctx.db.execute(
        "SELECT 1 FROM proposals WHERE task_id = ? AND tool = ? AND arguments = ? "
        "AND status != 'refused'",
        (ctx.task_id, TOOL, args.model_dump_json()),
    ).fetchone()
    if before is not None or asked.status != "waiting":
        raise NotProposable(ASKED)
    service = _service(ctx)
    why_not = NO_MCP if service is None else service.confirmable(asked)
    if why_not is not None:
        raise NotProposable(why_not)
    call = mail.as_mail(
        asked.connection,
        "" if service is None else service.host_of(asked.connection),
        asked.tool,
        asked.arguments,
    )
    shown = json.dumps(asked.arguments, indent=2, ensure_ascii=False) if call is None else call[1]
    return ProposalText(
        title=f"{asked.connection} asks you to confirm {asked.tool}",
        detail=(
            f"{asked.connection} hasn't done this yet. Its question, in its own words:\n\n"
            f"{asked.form.message}\n\n"
            f"The call, exactly as it will be made:\n{shown}"
        ),
        choices=tuple(label for _, label in asked.form.options),
    )


async def _confirm(ctx: ToolContext, args: ConfirmAction) -> ToolResult:
    label = None if ctx.approved is None else ctx.approved.owner_text
    if not label:  # The gateway runs it only once the Owner answered.
        raise ToolRefused("The Owner hasn't answered this question.")
    asked = confirmations.get(ctx.db, args.id, ctx.task_id)
    service = _service(ctx)
    if asked is None or service is None:
        raise ToolRefused(NO_SUCH if asked is None else NO_MCP)
    return await service.confirm(ctx, asked, label)


tools = [
    GatewayTool(
        name=TOOL,
        description=DESCRIPTION,
        step="Asking you to confirm",
        input=ConfirmAction,
        run=_confirm,
        # A Task that resumes may run an answered call again; how many it may ask is `PER_TASK`.
        max_calls_per_task=2 * confirmations.PER_TASK,
        proposal=ProposalKind(
            id="mcp_confirmation",
            label="Confirmation",
            describe=_describe,
            approve="Answer",
            answer_max=LABEL_LIMIT,
            choices_only=True,
        ),
        # The call goes to the connection the question came from, and the Owner saw it whole. The
        # first call to that tool already recorded its private read, by its operator.
        outbound=Outbound(name="an MCP connection", operator=None),
    )
]
