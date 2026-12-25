"""The monthly limit for Claude (qbot#37), on top of each Task's budget.

- **Spend** is the sum of every Task's estimated cost (`tasks.cost`, which includes the routing
  question) for the Tasks started this month, from the 1st in the Owner's time zone, those the
  Owner has deleted since too (`deleted_task_costs`). Tasks on Ollama cost $0, so they don't count.
- **A new Task on Claude** doesn't start once spend reaches the limit (`limit_reached`).
- **A running Task's budget** is the smaller of its own budget and what is left this month
  (`task_budget`).
"""

import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, tzinfo

from qbot.deps import timestamp
from qbot.model.catalog import dollars

LIMIT_MIN_USD = 1.0
LIMIT_MAX_USD = 500.0
LIMIT_DEFAULT_USD = 10.0

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def month_start(now: datetime, zone: tzinfo) -> datetime:
    """Midnight on the 1st of `now`'s month, in `zone`."""
    local = now.astimezone(zone)
    return datetime(local.year, local.month, 1, tzinfo=zone)


def next_month(now: datetime, zone: tzinfo) -> datetime:
    """Midnight on the 1st of the month after `now`'s, in `zone`."""
    start = month_start(now, zone)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return datetime(year, month, 1, tzinfo=zone)


def limit_problem(usd: float) -> str | None:
    """Why `usd` can't be the monthly limit, if it can't: dollars and whole cents, in bounds."""
    if not math.isfinite(usd):
        return "The monthly limit is a number of dollars, like 10 or 25.50."
    if usd < LIMIT_MIN_USD or usd > LIMIT_MAX_USD:
        return f"The monthly limit is from {dollars(LIMIT_MIN_USD)} to {dollars(LIMIT_MAX_USD)}."
    if abs(usd * 100 - round(usd * 100)) > 1e-9:
        return "The monthly limit is in whole cents, like 10 or 25.50."
    return None


def _until(now: datetime, zone: tzinfo) -> str:
    """ "1 January": when the next month starts."""
    then = next_month(now, zone)
    return f"{then.day} {MONTHS[then.month - 1]}"


def spent_usd(
    db: sqlite3.Connection, now: datetime, zone: tzinfo, *, excluding: str | None = None
) -> float:
    """What the Tasks started this month cost, but for Task `excluding`."""
    since = timestamp(month_start(now, zone))
    row = db.execute(
        "SELECT (SELECT COALESCE(SUM(json_extract(cost, '$.usd')), 0) FROM tasks "
        "WHERE started_at >= ? AND cost IS NOT NULL AND id IS NOT ?) + "
        "(SELECT COALESCE(SUM(usd), 0) FROM deleted_task_costs WHERE started_at >= ?)",
        (since, excluding, since),
    ).fetchone()
    return float(row[0])


def limit_reached(spent: float, limit_usd: float, now: datetime, zone: tzinfo) -> str:
    """Why a new Task on Claude doesn't start."""
    return (
        f"qbot has spent ${spent:.2f} of its {dollars(limit_usd)} monthly limit for Claude. "
        f"Raise the limit in Settings → Model, or wait until {_until(now, zone)}."
    )


def limit_stop(limit_usd: float, task_spent: float, now: datetime, zone: tzinfo) -> str:
    """The line a Task ends with when the month's limit, not its own budget, stopped it."""
    return (
        f"qbot stopped this Task at its {dollars(limit_usd)} monthly limit for Claude, after "
        f"this Task spent about ${task_spent:.2f}. Raise the limit in Settings → Model, or wait "
        f"until {_until(now, zone)}."
    )


@dataclass(frozen=True)
class Budget:
    """A run's budget on Claude, and the monthly limit if that is what sets it."""

    usd: float
    monthly_limit_usd: float | None


def task_budget(
    db: sqlite3.Connection,
    now: datetime,
    zone: tzinfo,
    *,
    task_id: str,
    task_budget_usd: float,
    limit_usd: float,
) -> Budget:
    """The smaller of the Task's own budget and what the other Tasks left of this month's limit.
    The Task's own spend counts against both: the gateway holds its whole usage against it."""
    left = max(limit_usd - spent_usd(db, now, zone, excluding=task_id), 0.0)
    if left < task_budget_usd:
        return Budget(usd=left, monthly_limit_usd=limit_usd)
    return Budget(usd=task_budget_usd, monthly_limit_usd=None)
