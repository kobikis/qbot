"""A Task's charts, kept with it (`tasks.charts`): what the model asked qbot to draw under its
answer. Numbers and short words only, checked by `show_chart`'s strict input; the UI draws them
as SVG of its own, so nothing the model writes is ever markup and nothing remote loads."""

import json
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel

type Kind = Literal["line", "bar"]


class ChartSeries(BaseModel):
    name: str
    # One number per label, or None where there is none (a gap).
    values: list[float | None]


class Chart(BaseModel):
    """How the UI gets a chart (`TaskView.charts`)."""

    title: str
    kind: Kind
    unit: str
    labels: list[str]
    series: list[ChartSeries]
    source: str


def charts(db: sqlite3.Connection, task_id: str) -> list[Chart]:
    row = db.execute("SELECT charts FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return [] if row is None else from_json(row[0])


def from_json(text: str) -> list[Chart]:
    return [Chart.model_validate(item["chart"]) for item in json.loads(text)]


def add(db: sqlite3.Connection, task_id: str, call_id: str | None, chart: Chart) -> bool:
    """Adds `chart` to the Task; False when this call already did (a resumed Task's re-run)."""
    row = db.execute("SELECT charts FROM tasks WHERE id = ?", (task_id,)).fetchone()
    kept: list[dict[str, Any]] = [] if row is None else json.loads(row[0])
    if call_id is not None and any(item.get("call") == call_id for item in kept):
        return False
    kept.append({"call": call_id, "chart": chart.model_dump()})
    db.execute("UPDATE tasks SET charts = ? WHERE id = ?", (json.dumps(kept), task_id))
    return True


def count(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute("SELECT charts FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return 0 if row is None else len(json.loads(row[0]))
