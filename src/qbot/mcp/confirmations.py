"""The questions MCP servers asked before making a call, in the app's database (migration
`0024_mcp_confirmations.sql`). Plain functions on a connection in a transaction.

A row holds the call exactly as it was made, so the Owner's choice goes with that same call and
no other. Its choice is sent once: `begin` moves it from waiting to sending, and a Task resumed in
between is told that the outcome isn't known, never sends it again.
"""

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from qbot.mcp.confirming import Form

# At most this many a Task: each is a stop for the Owner.
PER_TASK = 10


@dataclass(frozen=True)
class Lines:
    """The lines under the answer for a call made for a Proposal of qbot's own (a Reply): what to
    say when it is done, and when it isn't (the reason follows). The model then hears only those
    outcomes, never the server's words."""

    done: str
    failed: str


@dataclass(frozen=True)
class Confirmation:
    id: str
    connection: str
    server_id: str
    tool: str
    pinned_version: str
    arguments: dict[str, Any]
    form: Form
    status: Literal["waiting", "sending", "done"]
    result: str | None
    result_line: str | None
    lines: Lines | None


def ask(
    db: sqlite3.Connection,
    *,
    task_id: str,
    connection: str,
    server_id: str,
    tool: str,
    pinned_version: str,
    arguments: dict[str, Any],
    form: Form,
    lines: Lines | None,
    now: str,
) -> str | None:
    """Keeps a server's question for the Owner; its id, or None when the Task has had its most."""
    (asked,) = db.execute(
        "SELECT COUNT(*) FROM mcp_confirmations WHERE task_id = ?", (task_id,)
    ).fetchone()
    if asked >= PER_TASK:
        return None
    confirmation_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO mcp_confirmations (id, task_id, connection, server_id, tool, "
        "pinned_version, arguments, request_key, field, message, options, request_state, "
        "done_line, failed_line, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            confirmation_id,
            task_id,
            connection,
            server_id,
            tool,
            pinned_version,
            json.dumps(arguments, ensure_ascii=False),
            form.request_key,
            form.field,
            form.message,
            json.dumps(form.options, ensure_ascii=False),
            form.request_state,
            None if lines is None else lines.done,
            None if lines is None else lines.failed,
            now,
        ),
    )
    return confirmation_id


def get(db: sqlite3.Connection, confirmation_id: str, task_id: str) -> Confirmation | None:
    """The question, if it was asked for this Task."""
    row = db.execute(
        "SELECT * FROM mcp_confirmations WHERE id = ? AND task_id = ?", (confirmation_id, task_id)
    ).fetchone()
    if row is None:
        return None
    return Confirmation(
        id=row["id"],
        connection=row["connection"],
        server_id=row["server_id"],
        tool=row["tool"],
        pinned_version=row["pinned_version"],
        arguments=json.loads(row["arguments"]),
        form=Form(
            request_key=row["request_key"],
            field=row["field"],
            message=row["message"],
            options=tuple((value, label) for value, label in json.loads(row["options"])),
            request_state=row["request_state"],
        ),
        status=row["status"],
        result=row["result"],
        result_line=row["result_line"],
        lines=None
        if row["done_line"] is None
        else Lines(done=row["done_line"], failed=row["failed_line"]),
    )


def begin(db: sqlite3.Connection, confirmation_id: str) -> bool:
    """The Owner's choice is about to be sent. False if it already was."""
    changed = db.execute(
        "UPDATE mcp_confirmations SET status = 'sending' WHERE id = ? AND status = 'waiting'",
        (confirmation_id,),
    ).rowcount
    return changed == 1


def finish(db: sqlite3.Connection, confirmation_id: str, text: str, line: str | None) -> None:
    db.execute(
        "UPDATE mcp_confirmations SET status = 'done', result = ?, result_line = ? WHERE id = ?",
        (text, line, confirmation_id),
    )
