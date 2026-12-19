"""Sessions: a random token in an HttpOnly cookie, kept in the database only as its hash."""

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta

from qbot.deps import timestamp

SESSION_LENGTH = timedelta(days=30)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start(db: sqlite3.Connection, now: datetime) -> str:
    """A new session for the Owner. Returns its token, for the cookie."""
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at <= ?", (timestamp(now),))
    db.execute(
        "INSERT INTO sessions (token_hash, created_at, expires_at) VALUES (?, ?, ?)",
        (_hash(token), timestamp(now), timestamp(now + SESSION_LENGTH)),
    )
    return token


def is_valid(db: sqlite3.Connection, token: str, now: datetime) -> bool:
    row = db.execute(
        "SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?",
        (_hash(token), timestamp(now)),
    ).fetchone()
    return row is not None


def end(db: sqlite3.Connection, token: str) -> None:
    db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
