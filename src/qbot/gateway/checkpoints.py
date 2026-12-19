"""Checkpoint read and write for the agent's checkpointer (`qbot.agent.checkpointer`).

Blobs are stored as given and never decoded by the app. Every call is for the thread of the
calling Task's grant; the agent can't name another.
"""

import base64
import binascii
import sqlite3
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from qbot.gateway.anthropic import Refused

MAX_BLOB_BYTES = 16 * 1024 * 1024
MAX_WRITES = 256

_Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]
_Ns = Annotated[str, Field(max_length=512, pattern=r"^[\x20-\x7e]*$")]
_Type = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")]
_Blob = Annotated[str, Field(max_length=(MAX_BLOB_BYTES * 4) // 3 + 4)]
_Channel = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[\x20-\x7e]+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class GetCheckpoint(_Strict):
    checkpoint_ns: _Ns
    checkpoint_id: _Id | None = None


class ListCheckpoints(_Strict):
    checkpoint_ns: _Ns | None = None
    before: _Id | None = None


class PutCheckpoint(_Strict):
    checkpoint_ns: _Ns
    checkpoint_id: _Id
    parent_id: _Id | None = None
    type: _Type
    checkpoint: _Blob
    metadata_type: _Type
    metadata: _Blob


class Write(_Strict):
    idx: Annotated[int, Field(ge=-16, le=100_000)]
    channel: _Channel
    type: _Type
    value: _Blob


class PutWrites(_Strict):
    checkpoint_ns: _Ns
    checkpoint_id: _Id
    task_id: _Id
    task_path: Annotated[str, Field(max_length=1024, pattern=r"^[\x20-\x7e]*$")]
    writes: Annotated[list[Write], Field(max_length=MAX_WRITES)]


def _bytes(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error:
        raise Refused(400, "A checkpoint blob is base64.") from None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _writes(db: sqlite3.Connection, thread: str, ns: str, checkpoint_id: str) -> list[Any]:
    rows = db.execute(
        "SELECT task_id, channel, type, value FROM agent_checkpoint_writes "
        "WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ? "
        "ORDER BY task_path, task_id, idx",
        (thread, ns, checkpoint_id),
    ).fetchall()
    return [
        {
            "task_id": r["task_id"],
            "channel": r["channel"],
            "type": r["type"],
            "value": _b64(r["value"]),
        }
        for r in rows
    ]


def _row(db: sqlite3.Connection, thread: str, row: sqlite3.Row) -> dict[str, Any]:
    return {
        "checkpoint_ns": row["checkpoint_ns"],
        "checkpoint_id": row["checkpoint_id"],
        "parent_id": row["parent_id"],
        "type": row["type"],
        "checkpoint": _b64(row["checkpoint"]),
        "metadata_type": row["metadata_type"],
        "metadata": _b64(row["metadata"]),
        "writes": _writes(db, thread, row["checkpoint_ns"], row["checkpoint_id"]),
    }


def get(db: sqlite3.Connection, thread: str, body: GetCheckpoint) -> dict[str, Any] | None:
    if body.checkpoint_id is not None:
        row = db.execute(
            "SELECT * FROM agent_checkpoints "
            "WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
            (thread, body.checkpoint_ns, body.checkpoint_id),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT * FROM agent_checkpoints WHERE thread_id = ? AND checkpoint_ns = ? "
            "ORDER BY checkpoint_id DESC LIMIT 1",
            (thread, body.checkpoint_ns),
        ).fetchone()
    return None if row is None else _row(db, thread, row)


def list_(db: sqlite3.Connection, thread: str, body: ListCheckpoints) -> list[dict[str, Any]]:
    query = "SELECT * FROM agent_checkpoints WHERE thread_id = ?"
    params: list[str] = [thread]
    if body.checkpoint_ns is not None:
        query += " AND checkpoint_ns = ?"
        params.append(body.checkpoint_ns)
    if body.before is not None:
        query += " AND checkpoint_id < ?"
        params.append(body.before)
    query += " ORDER BY checkpoint_id DESC LIMIT 100"
    return [_row(db, thread, row) for row in db.execute(query, params).fetchall()]


def put(db: sqlite3.Connection, thread: str, body: PutCheckpoint) -> None:
    checkpoint, metadata = _bytes(body.checkpoint), _bytes(body.metadata)
    if len(checkpoint) > MAX_BLOB_BYTES or len(metadata) > MAX_BLOB_BYTES:
        raise Refused(413, "That checkpoint is too large.")
    db.execute(
        "INSERT OR REPLACE INTO agent_checkpoints (thread_id, checkpoint_ns, checkpoint_id, "
        "parent_id, type, checkpoint, metadata_type, metadata) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            thread,
            body.checkpoint_ns,
            body.checkpoint_id,
            body.parent_id,
            body.type,
            checkpoint,
            body.metadata_type,
            metadata,
        ),
    )


def put_writes(db: sqlite3.Connection, thread: str, body: PutWrites) -> None:
    # As LangGraph's own savers: a special write (an error, an interrupt…) replaces one stored
    # before; an ordinary write already stored for this task and index is kept.
    replace = all(write.idx < 0 for write in body.writes)
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    for write in body.writes:
        value = _bytes(write.value)
        if len(value) > MAX_BLOB_BYTES:
            raise Refused(413, "That checkpoint write is too large.")
        db.execute(
            f"{verb} INTO agent_checkpoint_writes (thread_id, checkpoint_ns, checkpoint_id, "
            "task_id, idx, channel, type, value, task_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                thread,
                body.checkpoint_ns,
                body.checkpoint_id,
                body.task_id,
                write.idx,
                write.channel,
                write.type,
                value,
                body.task_path,
            ),
        )
