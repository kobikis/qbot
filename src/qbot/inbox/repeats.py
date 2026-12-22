"""No repeated proposals of a Schedule or a Watch (qbot#62). The morning digest sees the same flight
every day; qbot mustn't ask about it every day. For `propose_schedule` and `propose_watch`:

- one identical to a Proposal already waiting (of any Task) isn't opened again, and the agent is
  told it waits;
- one the Owner rejected is refused for 30 days after (their own Reject only: not a run that a
  Schedule's next run replaced, qbot#44);
- a Task opens at most 3, Schedules and Watches together.

"Identical" is the area's own key for what the words were read as (`schedule_key`, `watch_key`),
not their spelling; a stored Proposal's words are read again as of when it was opened, so its
"tomorrow" stays the day it meant. One that exists already (approved, or the Owner's own) is the
area's to refuse while it exists. Each area's `describe` calls `check` after reading the words;
`open_pause` adds each row before describing the next call, so calls of one pause count too.
"""

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta

from qbot.deps import timestamp
from qbot.gateway.tools import NotProposable

KINDS = ("schedule", "watch")
PER_TASK = 3
REJECTED_FOR = timedelta(days=30)

TOO_MANY = (
    f"This Task has already proposed {PER_TASK} Schedules and Watches, the most one Task may. "
    "Answer with what you have."
)

type KeyOf = Callable[[str, datetime], str | None]
"""What a stored Proposal's words, read as of when it was opened, were read as; None for words
that no longer read."""

_KIND_WORDS = {"schedule": "Schedule", "watch": "Watch"}


def _same(rows: list[sqlite3.Row], key: str, key_of: KeyOf) -> sqlite3.Row | None:
    for row in rows:
        words = json.loads(row["arguments"]).get("words")
        opened = datetime.fromisoformat(row["created_at"])
        if isinstance(words, str) and key_of(words, opened) == key:
            return row
    return None


def check(
    db: sqlite3.Connection, *, task_id: str, kind: str, key: str, key_of: KeyOf, now: datetime
) -> None:
    """Raises `NotProposable` in words for the model when the Proposal of `kind` read as `key`
    would repeat one (see the module's docstring)."""
    what = _KIND_WORDS.get(kind, kind)
    waiting = db.execute(
        "SELECT arguments, created_at FROM proposals WHERE kind = ? AND status = 'waiting'",
        (kind,),
    ).fetchall()
    if _same(waiting, key, key_of) is not None:
        raise NotProposable(
            f"The same {what} already waits for the Owner's approval in the Inbox, so it wasn't "
            "proposed again. Don't propose it again."
        )
    rejected = db.execute(
        "SELECT arguments, created_at, decided_at FROM proposals WHERE kind = ? "
        "AND status = 'rejected' AND decided_by = 'owner' AND decided_at > ? "
        "ORDER BY decided_at DESC",
        (kind, timestamp(now - REJECTED_FOR)),
    ).fetchall()
    if (row := _same(rejected, key, key_of)) is not None:
        until = datetime.fromisoformat(row["decided_at"]) + REJECTED_FOR
        raise NotProposable(
            f"The Owner rejected the same {what} on {row['decided_at'][:10]}, so it can't be "
            f"proposed again before {until.date().isoformat()}. Don't propose it."
        )
    placeholders = ", ".join("?" for _ in KINDS)
    (opened,) = db.execute(
        f"SELECT COUNT(*) FROM proposals WHERE task_id = ? AND kind IN ({placeholders}) "  # noqa: S608 - placeholders only
        "AND status != 'refused'",
        (task_id, *KINDS),
    ).fetchone()
    if opened >= PER_TASK:
        raise NotProposable(TOO_MANY)
