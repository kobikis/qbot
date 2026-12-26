"""Gateway tools as an MCP connection makes them, searchable (`qbot.agent.tool_search`): a
quote and a rating from a pretend market-data server, one needing the Owner's approval, beside
qbot's own private read (`read_notes`), which is given up front. `CALLS` records each run."""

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
CHARTS = Outbound(name="charts", operator="charts.example")


class Text(ToolInput):
    text: Annotated[str, Field(min_length=1, max_length=200)]


def _ran(name: str):
    def run(_: ToolContext, args: Text) -> ToolResult:
        CALLS.append(f"{name}: {args.text}")
        return ToolResult(text=f"{name} did {args.text}.")

    return run


def _describe(_: ToolContext, args: Text) -> ProposalText:
    return ProposalText(title="Rate a share", detail=args.text)


ASKS = ProposalKind(id="mcp_call", label="MCP call", describe=_describe)


def fake_tool(name: str, description: str, **extra: object) -> GatewayTool[Text]:
    return GatewayTool(
        name=name,
        description=description,
        step=f"Running {name}",
        input=Text,
        run=_ran(name),
        max_calls_per_task=5,
        **extra,  # pyright: ignore[reportArgumentType]
    )


tools = [
    fake_tool("read_notes", "Reads the Owner's notes.", private_read=True),
    fake_tool(
        "charts__get_quote",
        "The current price of a share, by its ticker.",
        outbound=CHARTS,
        searchable=True,
    ),
    fake_tool(
        "charts__get_rating",
        "Analysts' rating of a share.",
        outbound=CHARTS,
        searchable=True,
        proposal=ASKS,
    ),
]
