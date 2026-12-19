"""The Owner's record and passkeys in the database."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from qbot.auth import recovery
from qbot.deps import timestamp


@dataclass(frozen=True)
class Passkey:
    credential_id: bytes
    public_key: bytes
    sign_count: int


def user_handle(db: sqlite3.Connection) -> bytes | None:
    row = db.execute("SELECT user_handle FROM owner WHERE id = 1").fetchone()
    return None if row is None else bytes(row["user_handle"])


def has_passkey(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM passkeys LIMIT 1").fetchone() is not None


def passkeys(db: sqlite3.Connection) -> list[Passkey]:
    rows = db.execute("SELECT credential_id, public_key, sign_count FROM passkeys").fetchall()
    return [
        Passkey(bytes(r["credential_id"]), bytes(r["public_key"]), r["sign_count"]) for r in rows
    ]


def find_passkey(db: sqlite3.Connection, credential_id: bytes) -> Passkey | None:
    row = db.execute(
        "SELECT credential_id, public_key, sign_count FROM passkeys WHERE credential_id = ?",
        (credential_id,),
    ).fetchone()
    if row is None:
        return None
    return Passkey(bytes(row["credential_id"]), bytes(row["public_key"]), row["sign_count"])


def create(db: sqlite3.Connection, handle: bytes, now: datetime) -> str:
    """Records the Owner. Returns their first recovery code."""
    code = recovery.new_code()
    db.execute(
        "INSERT INTO owner (id, user_handle, recovery_code_hash, created_at) VALUES (1, ?, ?, ?)",
        (handle, recovery.code_hash(code), timestamp(now)),
    )
    return code


def add_passkey(db: sqlite3.Connection, passkey: Passkey, now: datetime) -> None:
    db.execute(
        "INSERT INTO passkeys (credential_id, public_key, sign_count, created_at)"
        " VALUES (?, ?, ?, ?)",
        (passkey.credential_id, passkey.public_key, passkey.sign_count, timestamp(now)),
    )


def passkey_used(
    db: sqlite3.Connection, credential_id: bytes, sign_count: int, now: datetime
) -> None:
    db.execute(
        "UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE credential_id = ?",
        (sign_count, timestamp(now), credential_id),
    )


def recover(db: sqlite3.Connection, code: str) -> str | None:
    """Spends the recovery code: removes every passkey and session, and returns a new code.
    None if `code` isn't the Owner's current one."""
    row = db.execute("SELECT recovery_code_hash FROM owner WHERE id = 1").fetchone()
    if row is None or not recovery.matches(code, row["recovery_code_hash"]):
        return None
    new_code = recovery.new_code()
    db.execute(
        "UPDATE owner SET recovery_code_hash = ? WHERE id = 1", (recovery.code_hash(new_code),)
    )
    db.execute("DELETE FROM passkeys")
    db.execute("DELETE FROM sessions")
    return new_code
