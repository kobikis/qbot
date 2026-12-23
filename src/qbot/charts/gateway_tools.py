"""`show_chart`: the model asks qbot to draw a chart under its answer (qbot#84).

The input is strict and capped: a title, a kind, a unit, the labels along the bottom, up to four
series of finite numbers (one per label, or a gap), and where the figures came from. qbot keeps
it with the Task (`qbot.charts.store`, once per call id, so a resumed Task's re-run adds nothing)
and adds a line under the answer naming it. The web UI draws it as SVG of its own
(`web/src/components/chart.tsx`); Slack and Telegram get it as a picture qbot drew
(`qbot.charts.picture`, qbot#86): no markup from the model, nothing remote. It reads nothing
of the Owner's and sends nothing out.
"""

import re
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from qbot.charts import store
from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolResult

MAX_PER_TASK = 3
MAX_LABELS = 60
MAX_SERIES = 4
VALUE_LIMIT = 1e15

# Control characters, line breaks and bidi overrides: what can't be in one line of plain text.
_NOT_TEXT = re.compile(r"[\u0000-\u001f\u007f-\u009f\u200e\u200f\u2028-\u202e\u2066-\u2069]")

type Value = Annotated[float, Field(ge=-VALUE_LIMIT, le=VALUE_LIMIT, allow_inf_nan=False)]


class Series(ToolInput):
    name: Annotated[str, Field(min_length=1, max_length=40)]
    values: Annotated[list[Value | None], Field(min_length=2, max_length=MAX_LABELS)]


class ShowChart(ToolInput):
    title: Annotated[str, Field(min_length=1, max_length=80)]
    kind: Literal["line", "bar"]
    unit: Annotated[str, Field(max_length=16)] = ""
    labels: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=24)]],
        Field(min_length=2, max_length=MAX_LABELS),
    ]
    series: Annotated[list[Series], Field(min_length=1, max_length=MAX_SERIES)]
    source: Annotated[str, Field(min_length=1, max_length=120)]

    @model_validator(mode="after")
    def _one_value_per_label(self) -> Self:
        words = [self.title, self.unit, self.source, *self.labels, *(s.name for s in self.series)]
        if any(_NOT_TEXT.search(word) or (word and not word.strip()) for word in words):
            raise ValueError("every title, label, name, unit and source is one line of plain text")
        for one in self.series:
            if len(one.values) != len(self.labels):
                raise ValueError(
                    f"series {one.name} has {len(one.values)} values for {len(self.labels)} labels"
                )
            if all(value is None for value in one.values):
                raise ValueError(f"series {one.name} has no values")
        names = [one.name for one in self.series]
        if len(set(names)) != len(names):
            raise ValueError("each series needs a name of its own")
        return self


DESCRIPTION = (
    "Draw a chart under your answer, from numbers you found in this Task. Use it when the Owner "
    "asks how something changed over time (a price over a year, a fare day by day) or to compare "
    "a few things (prices at several shops): kind `line` for over time, `bar` for comparing. "
    "`labels` run along the bottom (dates, months or names, oldest first), and each series has "
    "one value per label, null where you have none. Use only numbers from your tools, never "
    "made-up or estimated ones, say in `source` where they came from, and keep the key figures "
    "in your answer's text too. The Owner sees it in qbot's web app, Slack and Telegram."
)


def _show(ctx: ToolContext, args: ShowChart) -> ToolResult:
    if store.count(ctx.db, ctx.task_id) >= MAX_PER_TASK:
        return ToolResult(text=f"This Task already has its {MAX_PER_TASK} charts.")
    chart = store.Chart(
        title=args.title,
        kind=args.kind,
        unit=args.unit,
        labels=list(args.labels),
        series=[store.ChartSeries(name=s.name, values=list(s.values)) for s in args.series],
        source=args.source,
    )
    if store.add(ctx.db, ctx.task_id, ctx.call_id, chart):
        ctx.add_answer_line(f"Chart: {args.title}")
    return ToolResult(text="Drawn under your answer. Don't describe the chart or link to it.")


tools = [
    GatewayTool(
        name="show_chart",
        description=DESCRIPTION,
        step="Drawing a chart",
        input=ShowChart,
        run=_show,
        max_calls_per_task=MAX_PER_TASK,
    )
]
