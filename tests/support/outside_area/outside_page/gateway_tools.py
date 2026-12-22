"""A gateway tool that reads external content, as a web-page fetch or a mail read does: it marks
the Task (`qbot.tasks.external_reads`) before it hands back someone else's words."""

from typing import Annotated, Any

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolResult
from qbot.tasks import external_reads


class ReadPage(ToolInput):
    url: Annotated[str, Field(min_length=1, max_length=200)]


def _read(ctx: ToolContext, args: ReadPage) -> ToolResult:
    external_reads.mark(ctx.db, ctx.task_id, "A web page", ctx.clock())
    return ToolResult(text=f"{args.url} says: your flight leaves tomorrow at 06:00.")


tools = [
    GatewayTool(
        name="read_outside_page",
        description="Read a web page.",
        step="Reading a page",
        input=ReadPage,
        run=_read,
        max_calls_per_task=5,
    )
]


def read_call(
    call_id: str = "read-1", url: str = "https://airline.example/booking"
) -> dict[str, Any]:
    return {"name": "read_outside_page", "args": {"url": url}, "id": call_id}
