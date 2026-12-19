"""A gateway tool as an area writes one (see qbot.gateway.tools): here, a pretend note search."""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolResult


class SearchNotes(ToolInput):
    query: Annotated[str, Field(min_length=1, max_length=50)]
    limit: Annotated[int, Field(ge=1, le=10)] = 3


def _search(ctx: ToolContext, args: SearchNotes) -> ToolResult:
    ctx.add_answer_line(f"Searched notes for {args.query}.")
    return ToolResult(text=f"{args.limit} notes about {args.query} " + "x" * 100)


tools = [
    GatewayTool(
        name="search_notes",
        description="Search the Owner's notes.",
        step="Searching your notes",
        input=SearchNotes,
        run=_search,
        max_calls_per_task=2,
        max_result_chars=40,
    )
]
