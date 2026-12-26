"""Deleting a Conversation: its Tasks (questions, answers, steps and charts), the agent's saved
thread, its Proposals and Skill offers, and what Memory kept of it.

What the Owner got out of it stays: Notes, Lists, To-dos, Facts, Skills, Schedules and Watches,
tracked values and Reply examples, each with its own Delete or Forget. So does what it cost
(`deleted_task_costs`), or deleting would raise the monthly limit.

Every table that names a Task or a Conversation is in `BY_TASK`, `BY_CONVERSATION` or `KEPT`:
`tests/test_conversation_delete.py` fails for a new one that isn't.
"""

import sqlite3

from qbot.conversations import store
from qbot.memory.store import forget_conversation

BUSY = (
    "qbot is still working in this chat, or waits for you in the Inbox. Delete it once that's done."
)
DRAFTING = "qbot is drafting a Skill from this chat. Delete it once that's done."

# Rows that go with a Task, by the column that names it.
BY_TASK = {
    "browser_calls": "task_id",
    "browser_steps": "task_id",
    "mcp_confirmations": "task_id",
    "proposals": "task_id",
    # Also what a Schedule's run was: left behind, Slack and Telegram would look for its Task.
    "schedule_runs": "task_id",
    "skill_drafts": "task_id",
    "skill_offers": "task_id",
    "skill_uses": "task_id",
    "surface_tasks": "task_id",
    "task_agent_runs": "task_id",
    "task_external_reads": "task_id",
    "task_file_names": "task_id",
    "task_origins": "task_id",
    "task_private_reads": "task_id",
    "telegram_messages": "task_id",
    "telegram_status": "task_id",
    # Unused since qbot#152, with `telegram_posts` below, until qbot#154 drops them.
    "telegram_tasks": "task_id",
    "watch_firings": "task_id",
}
# Rows that go with the Conversation. `agent_checkpoint_writes.task_id` is LangGraph's own.
BY_CONVERSATION = {
    "agent_checkpoint_writes": "thread_id",
    "agent_checkpoints": "thread_id",
    "surface_threads": "conversation_id",
    # Last: its messages go with it.
    "conversation_tasks": "conversation_id",
}
# The Owner's own things, that say which Task they came from.
KEPT = ("list_items", "reply_examples", "todos", "tracked_points")


class Busy(Exception):
    """Why the Conversation can't be deleted now, in the Owner's words."""


def delete(db: sqlite3.Connection, conversation_id: str) -> None:
    """Deletes the Conversation, in the caller's write transaction. Raises `Busy` while a Task of
    it works, waits, or is being made into a Skill."""
    if store.busy(db, conversation_id):
        raise Busy(BUSY)
    # Its Tasks, by a query of its own, so a long Conversation needs no long list of ids.
    tasks = "SELECT task_id FROM conversation_tasks WHERE conversation_id = ?"
    mine = (conversation_id,)
    drafting = db.execute(
        f"SELECT 1 FROM skill_drafts d JOIN tasks t ON t.id = d.task_id "  # noqa: S608 - no input
        f"WHERE t.status = 'working' AND d.source_task_id IN ({tasks}) LIMIT 1",
        mine,
    ).fetchone()
    if drafting is not None:
        raise Busy(DRAFTING)

    db.execute(
        "INSERT INTO deleted_task_costs (started_at, usd) "  # noqa: S608 - no input
        "SELECT started_at, json_extract(cost, '$.usd') FROM tasks "
        f"WHERE json_extract(cost, '$.usd') > 0 AND id IN ({tasks})",
        mine,
    )
    forget_conversation(db, conversation_id)
    # Which messages showed its Proposals and offers, on Slack and Telegram.
    for table in ("surface_messages", "telegram_posts"):
        for kind, source in (("proposal", "proposals"), ("offer", "skill_offers")):
            db.execute(
                f"DELETE FROM {table} WHERE kind = ? AND ref IN "  # noqa: S608 - names above
                f"(SELECT id FROM {source} WHERE task_id IN ({tasks}))",
                (kind, conversation_id),
            )
    # A Skill drafted from it, in a Conversation of its own, holds the request it came from.
    db.execute(f"DELETE FROM skill_drafts WHERE source_task_id IN ({tasks})", mine)  # noqa: S608
    db.execute(
        f"UPDATE skill_offers SET draft_task_id = NULL WHERE draft_task_id IN ({tasks})",  # noqa: S608
        mine,
    )
    for table, column in BY_TASK.items():
        db.execute(f"DELETE FROM {table} WHERE {column} IN ({tasks})", mine)  # noqa: S608
    db.execute(f"DELETE FROM tasks WHERE id IN ({tasks})", mine)  # noqa: S608
    for table, column in BY_CONVERSATION.items():
        db.execute(f"DELETE FROM {table} WHERE {column} = ?", mine)  # noqa: S608
    db.execute("DELETE FROM conversations WHERE id = ?", mine)
