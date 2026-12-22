"""The Owner's voice (qbot#61): when the Owner edits a Reply before Send, qbot keeps the pair, its
draft and what was sent, the last `KEPT` of them. It keeps none while Memory is paused
(`qbot.memory.store.paused`), and none for a Send without edits or a Save as draft.

They are the Owner's data, and reach a Task only through the agent's `reply_examples` (a private
read): never in Memory's entries, a Task's answer or its system prompt. Settings → Memory lists
them and forgets one or all (`qbot.replies.routes`); its Forget everything forgets them too.
"""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime

from qbot.deps import timestamp
from qbot.memory.store import paused

KEPT = 20
GONE = "That example was already forgotten."


class NotKept(Exception):
    """The example to forget isn't there."""


@dataclass(frozen=True)
class Example:
    id: str
    to: str
    subject: str
    draft: str
    sent: str
    kept_at: str


def keep(
    db: sqlite3.Connection,
    *,
    proposal_id: str,
    task_id: str,
    to: str,
    subject: str,
    draft: str,
    sent: str,
    now: datetime,
) -> bool:
    """Keeps one edited Send, unless Memory is paused or nothing was changed, and drops the
    oldest past `KEPT`. Once per Proposal: safe to run twice. Returns whether it kept one."""
    if draft == sent or paused(db):
        return False
    db.execute(
        "INSERT OR IGNORE INTO reply_examples (id, proposal_id, task_id, recipient, subject, "
        "draft, sent, kept_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, proposal_id, task_id, to, subject, draft, sent, timestamp(now)),
    )
    db.execute(
        "DELETE FROM reply_examples WHERE rowid NOT IN (SELECT rowid FROM reply_examples "
        "ORDER BY kept_at DESC, rowid DESC LIMIT ?)",
        (KEPT,),
    )
    return True


def listing(db: sqlite3.Connection, limit: int = KEPT) -> list[Example]:
    """Newest first."""
    rows = db.execute(
        "SELECT id, recipient, subject, draft, sent, kept_at FROM reply_examples "
        "ORDER BY kept_at DESC, rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [
        Example(
            id=row["id"],
            to=row["recipient"],
            subject=row["subject"],
            draft=row["draft"],
            sent=row["sent"],
            kept_at=row["kept_at"],
        )
        for row in rows
    ]


def forget(db: sqlite3.Connection, example_id: str) -> None:
    """Raises NotKept when it isn't there."""
    if db.execute("DELETE FROM reply_examples WHERE id = ?", (example_id,)).rowcount == 0:
        raise NotKept(GONE)


def forget_all(db: sqlite3.Connection) -> int:
    return db.execute("DELETE FROM reply_examples").rowcount
