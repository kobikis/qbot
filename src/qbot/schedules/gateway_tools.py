"""`track_value`: in a run of a Schedule, the model records a number the Schedule follows. The
name and unit are checked strictly, and qbot writes the line under the answer itself."""

from typing import Annotated

from pydantic import Field

from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolResult
from qbot.schedules import service
from qbot.schedules.tracked import PER_RUN, VALUE_LIMIT, TrackedRefused


class TrackValue(ToolInput):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    unit: Annotated[str, Field(max_length=40)] = ""
    number: Annotated[float, Field(ge=-VALUE_LIMIT, le=VALUE_LIMIT, allow_inf_nan=False)]


def _track(ctx: ToolContext, args: TrackValue) -> ToolResult:
    try:
        tracked = service.track(ctx.db, ctx.task_id, args.name, args.unit, args.number)
    except TrackedRefused as refused:
        return ToolResult(text=f"Not tracked: {refused}")
    if tracked.line is None:
        return ToolResult(text="Already tracked in this run.")
    ctx.add_answer_line(tracked.line)
    return ToolResult(text=f"Tracked. qbot shows the Owner: {tracked.line}")


tools = [
    GatewayTool(
        name="track_value",
        description=(
            "Only in a run of one of the Owner's Schedules: record a number the Schedule follows "
            "over time (a price, a rate, a count), as you found it today. `name` is at most 60 "
            "characters and stays the same from run to run; `unit` is at most 10 ($, USD, %), "
            "or empty; `number` is a plain number. qbot shows the change since the last run "
            f"under your answer. At most {PER_RUN} per run."
        ),
        step="Tracking a value",
        input=TrackValue,
        run=_track,
        max_calls_per_task=PER_RUN,
    )
]
