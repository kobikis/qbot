"""Telegram's rows in the app's database (migration `0008_telegram_messages.sql`). Each function
takes a connection in the caller's transaction."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from qbot.deps import timestamp

# A message within this long of the last answer continues its Conversation.
CONTINUES_FOR = timedelta(minutes=30)
# How far back a Schedule's run is still sent to Telegram when first seen.
RUNS_SEEN_FOR = timedelta(hours=1)

type Kind = Literal["asked", "schedule", "draft"]
type PostKind = Literal["proposal", "offer"]


@dataclass(frozen=True)
class TelegramTask:
    task_id: str
    chat_id: int
    kind: Kind
    status_message: int | None


def add_task(db: sqlite3.Connection, task_id: str, chat_id: int, kind: Kind, now: datetime) -> None:
    db.execute(
        "INSERT OR IGNORE INTO telegram_tasks (task_id, chat_id, kind, asked_at) "
        "VALUES (?, ?, ?, ?)",
        (task_id, chat_id, kind, timestamp(now)),
    )


def task(db: sqlite3.Connection, task_id: str) -> TelegramTask | None:
    row = db.execute("SELECT * FROM telegram_tasks WHERE task_id = ?", (task_id,)).fetchone()
    return None if row is None else _task(row)


def _task(row: sqlite3.Row) -> TelegramTask:
    return TelegramTask(row["task_id"], row["chat_id"], row["kind"], row["status_message"])


def unanswered(db: sqlite3.Connection) -> list[TelegramTask]:
    rows = db.execute(
        "SELECT * FROM telegram_tasks WHERE answered_at IS NULL ORDER BY asked_at, rowid"
    ).fetchall()
    return [_task(row) for row in rows]


def set_status_message(db: sqlite3.Connection, task_id: str, chat_id: int, message_id: int) -> None:
    db.execute(
        "UPDATE telegram_tasks SET status_message = ? WHERE task_id = ?", (message_id, task_id)
    )
    add_message(db, chat_id, message_id, task_id)


def add_message(db: sqlite3.Connection, chat_id: int, message_id: int, task_id: str) -> None:
    """One of the bot's messages is about the Task: a reply to it continues its Conversation."""
    db.execute(
        "INSERT OR REPLACE INTO telegram_messages (chat_id, message_id, task_id) VALUES (?, ?, ?)",
        (chat_id, message_id, task_id),
    )


def mark_answered(db: sqlite3.Connection, task_id: str, now: datetime) -> None:
    db.execute(
        "UPDATE telegram_tasks SET answered_at = ? WHERE task_id = ?", (timestamp(now), task_id)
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
        "SELECT t.answered_at, c.conversation_id FROM telegram_tasks t "
        "JOIN conversation_tasks c ON c.task_id = t.task_id "
        "WHERE t.chat_id = ? AND t.kind = 'asked' ORDER BY t.asked_at DESC, t.rowid DESC LIMIT 1",
        (chat_id,),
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
        "SELECT task_id FROM telegram_tasks WHERE chat_id = ? AND kind != 'draft' "
        "AND answered_at IS NOT NULL ORDER BY answered_at DESC, rowid DESC LIMIT 1",
        (chat_id,),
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


@dataclass(frozen=True)
class ScheduleRun:
    task_id: str
    schedule: int
    text: str
    late: bool


def new_schedule_runs(db: sqlite3.Connection, thread: str, now: datetime) -> list[ScheduleRun]:
    """Recent runs of Schedules that answer in this chat (`thread`) the bot hasn't followed yet:
    only those since it was set to answer here."""
    rows = db.execute(
        "SELECT r.task_id, r.schedule, r.late, s.text FROM schedule_runs r "
        "JOIN schedules s ON s.number = r.schedule "
        "WHERE s.thread = ? AND r.at >= ? "
        "AND (s.thread_since IS NULL OR r.at > s.thread_since) "
        "AND r.task_id NOT IN (SELECT task_id FROM telegram_tasks) ORDER BY r.at",
        (thread, timestamp(now - RUNS_SEEN_FOR)),
    ).fetchall()
    return [ScheduleRun(r["task_id"], r["schedule"], r["text"], bool(r["late"])) for r in rows]


# --- Proposals and offers shown with buttons ---


def posted(db: sqlite3.Connection, kind: PostKind) -> dict[str, tuple[int, int | None, bool]]:
    """What was posted: ref → (chat, message, settled)."""
    rows = db.execute(
        "SELECT ref, chat_id, message_id, settled FROM telegram_posts WHERE kind = ?", (kind,)
    ).fetchall()
    return {r["ref"]: (r["chat_id"], r["message_id"], bool(r["settled"])) for r in rows}


def add_post(
    db: sqlite3.Connection, kind: PostKind, ref: str, chat_id: int, message_id: int | None
) -> None:
    db.execute(
        "INSERT OR IGNORE INTO telegram_posts (kind, ref, chat_id, message_id) VALUES (?, ?, ?, ?)",
        (kind, ref, chat_id, message_id),
    )


def settle(db: sqlite3.Connection, kind: PostKind, ref: str) -> None:
    db.execute("UPDATE telegram_posts SET settled = 1 WHERE kind = ? AND ref = ?", (kind, ref))


def waiting_offers_under_telegram(db: sqlite3.Connection) -> list[str]:
    """Waiting Skill offers under a Task that answered on Telegram."""
    rows = db.execute(
        "SELECT o.id FROM skill_offers o JOIN telegram_tasks t ON t.task_id = o.task_id "
        "WHERE o.status = 'waiting' ORDER BY o.rowid"
    ).fetchall()
    return [row["id"] for row in rows]


def list_of_item(db: sqlite3.Connection, item_id: str) -> str | None:
    row = db.execute("SELECT note_id FROM list_items WHERE id = ?", (item_id,)).fetchone()
    return None if row is None else row["note_id"]
