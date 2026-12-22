"""Gateway tools as #16's MCP connections and a web-page fetch will make them, for the private-read
closing tests (see `qbot.gateway.private_reads`): qbot's own private reads (`read_notes`, and
`look_up_notes`, which may find nothing), a mail
read through Gmail (a private read held by googleapis.com), On tools of Slack and Calendar, a
connection the Owner let receive what qbot read, an Ask tool, and a web-page fetch. `CALLS`
records each run."""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import (
    GatewayTool,
    Outbound,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolResult,
)

CALLS: list[str] = []


class Text(ToolInput):
    text: Annotated[str, Field(min_length=1, max_length=200)]


def _ran(name: str):
    def run(_: ToolContext, args: Text) -> ToolResult:
        CALLS.append(f"{name}: {args.text}")
        return ToolResult(text=f"{name} did {args.text}.")

    return run


def _look_up(_: ToolContext, args: Text) -> ToolResult:
    """A private read that finds nothing for "nothing", as search_notes does with no match."""
    CALLS.append(f"look_up_notes: {args.text}")
    if args.text == "nothing":
        return ToolResult(text="No Notes match.", found_nothing=True)
    return ToolResult(text=f"A Note about {args.text}.")


def _describe(_: ToolContext, args: Text) -> ProposalText:
    return ProposalText(title="Send a Slack DM", detail=args.text)


SLACK = Outbound(name="Slack", operator="slack.com")
GMAIL = Outbound(name="Gmail", operator="googleapis.com")
CALENDAR = Outbound(name="Calendar", operator="googleapis.com")


def _tool(name: str, **extra: object) -> GatewayTool[Text]:
    return GatewayTool(
        name=name,
        description=f"{name}, for the closing tests.",
        step=f"Running {name}",
        input=Text,
        run=_ran(name),
        max_calls_per_task=5,
        **extra,  # pyright: ignore[reportArgumentType]
    )


tools = [
    _tool("read_notes", private_read=True),
    GatewayTool(
        name="look_up_notes",
        description="look_up_notes, for the closing tests.",
        step="Running look_up_notes",
        input=Text,
        run=_look_up,
        max_calls_per_task=5,
        private_read=True,
    ),
    _tool("search_mail", private_read=True, outbound=GMAIL),
    _tool("post_message", outbound=SLACK),
    _tool("create_event", outbound=CALENDAR),
    _tool(
        "log_entry",
        outbound=Outbound(name="Journal", operator="journal.example", may_receive_reads=True),
    ),
    _tool(
        "send_dm",
        outbound=SLACK,
        proposal=ProposalKind(id="slack_dm", label="Slack DM", describe=_describe),
    ),
    _tool("fetch_page", outbound=Outbound(name="Web pages", operator=None)),
]
