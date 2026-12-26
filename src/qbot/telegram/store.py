"""The Telegram bot's own rows in the app's database (migrations `0008_telegram_messages.sql` and
`0029_one_delivery.sql`), and what it asks of the rows every Surface shares: a Telegram Task's
place in `surface_tasks` is its chat's id. Each function takes a connection in the caller's
transaction."""

import sqlite3
from datetime import datetime, timedelta

from qbot.deps import timestamp

# A message within this long of the last answer continues its Conversation.
CONTINUES_FOR = timedelta(minutes=30)


def status_message(db: sqlite3.Connection, task_id: str) -> tuple[int, int] | None:
    """The chat and id of the Task's "working on it" message, if it has one."""
    row = db.execute(
        "SELECT t.place, m.message_id FROM telegram_status m "
        "JOIN surface_tasks t ON t.task_id = m.task_id WHERE m.task_id = ?",
        (task_id,),
    ).fetchone()
    return None if row is None else (int(row["place"]), row["message_id"])


def set_status_message(db: sqlite3.Connection, task_id: str, chat_id: int, message_id: int) -> None:
    db.execute(
        "INSERT OR REPLACE INTO telegram_status (task_id, message_id) VALUES (?, ?)",
        (task_id, message_id),
    )
    add_message(db, chat_id, message_id, task_id)


def with_status(db: sqlite3.Connection, chat_id: int) -> list[str]:
    """The Tasks asked in this chat that aren't answered yet and have a status message."""
    rows = db.execute(
        "SELECT t.task_id FROM surface_tasks t JOIN telegram_status m ON m.task_id = t.task_id "
        "JOIN tasks k ON k.id = t.task_id WHERE t.surface = 'telegram' AND t.place = ? "
        "AND t.answered = 0 AND k.status NOT IN ('done', 'failed') "
        "ORDER BY t.created_at, t.rowid",
        (str(chat_id),),
    ).fetchall()
    return [row["task_id"] for row in rows]


def add_message(db: sqlite3.Connection, chat_id: int, message_id: int, task_id: str) -> None:
    """One of the bot's messages is about the Task: a reply to it continues its Conversation."""
    db.execute(
        "INSERT OR REPLACE INTO telegram_messages (chat_id, message_id, task_id) VALUES (?, ?, ?)",
        (chat_id, message_id, task_id),
    )


def task_of_message(db: sqlite3.Connection, chat_id: int, message_id: int) -> str | None:
    row = db.execute(
        "SELECT task_id FROM telegram_messages WHERE chat_id = ? AND message_id = ?",
        (chat_id, message_id),
    ).fetchone()
    return None if row is None else row["task_id"]


def continued(db: sqlite3.Connection, chat_id: int, now: datetime) -> str | None:
    """The Conversation a message with no reply continues: that of the last Task asked here, if
    it hasn't been answered yet or was answered within the last 30 minutes."""
    row = db.execute(
        "SELECT t.answered_at, c.conversation_id FROM surface_tasks t "
        "JOIN conversation_tasks c ON c.task_id = t.task_id "
        "WHERE t.surface = 'telegram' AND t.place = ? AND t.kind = 'asked' "
        "ORDER BY t.created_at DESC, t.rowid DESC LIMIT 1",
        (str(chat_id),),
    ).fetchone()
    if row is None:
        return None
    if row["answered_at"] is None or row["answered_at"] >= timestamp(now - CONTINUES_FOR):
        return row["conversation_id"]
    return None


def latest_answered(db: sqlite3.Connection, chat_id: int) -> str | None:
    """The latest Task answered here that isn't drafting a Skill: what `save as skill` with no
    reply saves."""
    row = db.execute(
        "SELECT task_id FROM surface_tasks WHERE surface = 'telegram' AND place = ? "
        "AND kind != 'draft' AND answered = 1 AND answered_at IS NOT NULL "
        "ORDER BY answered_at DESC, rowid DESC LIMIT 1",
        (str(chat_id),),
    ).fetchone()
    return None if row is None else row["task_id"]


def set_fresh(db: sqlite3.Connection, chat_id: int, fresh: bool) -> None:
    db.execute(
        "INSERT INTO telegram_chats (chat_id, fresh_next) VALUES (?, ?) "
        "ON CONFLICT (chat_id) DO UPDATE SET fresh_next = excluded.fresh_next",
        (chat_id, int(fresh)),
    )


def fresh(db: sqlite3.Connection, chat_id: int) -> bool:
    row = db.execute(
        "SELECT fresh_next FROM telegram_chats WHERE chat_id = ?", (chat_id,)
    ).fetchone()
    return row is not None and bool(row["fresh_next"])


def proposal_at(db: sqlite3.Connection, chat_id: int, message_id: int) -> str | None:
    """The Proposal or Question that this message of the bot's shows."""
    row = db.execute(
        "SELECT ref FROM surface_messages WHERE surface = 'telegram' AND kind = 'proposal' "
        "AND place = ? AND message = ?",
        (str(chat_id), str(message_id)),
    ).fetchone()
    return None if row is None else row["ref"]


def list_of_item(db: sqlite3.Connection, item_id: str) -> str | None:
    row = db.execute("SELECT note_id FROM list_items WHERE id = ?", (item_id,)).fetchone()
    return None if row is None else row["note_id"]
