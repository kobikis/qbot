"""The Owner on a Surface: the one person Slack or Telegram answers (ported from
software-factory's slack-owner.ts and one-time-code.ts). Both prove who they are with
`OneTimeCode`: Slack's claim (`SIX_DIGITS`) and Telegram's pairing (`PAIRING_CODE`). Slack keeps
its Owner in `surface_owners` (`owner`, `set_owner`); Telegram keeps its Owner's user id in the
Keychain (`qbot.telegram.service`).

The Owner proves who they are there with a one-time code that qbot's Settings page shows: they
send it to the bot (`claim <code>` on Slack, the pairing code on Telegram), and the sender's id
there becomes the Surface's Owner. Anyone else gets a neutral reply and nothing runs.

The code is kept only as a keyed hash (a random key per code, in this process's memory),
compared in constant time, and works once, for `CODE_MINUTES`; `WRONG_TRIES` wrong tries void
it, and a new one replaces it. Restarting qbot cancels it.
"""

import hashlib
import hmac
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from qbot.deps import timestamp

type Surface = Literal["slack", "telegram"]

CODE_MINUTES = 10
WRONG_TRIES = 5

# Letters and digits that can't be mistaken for each other (no 0/O, 1/I/L).
_PAIRING_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True)
class CodeFormat:
    """How a kind of code looks: how a new one is made, and how a typed one is read."""

    generate: Callable[[], str]
    normalize: Callable[[str], str]


SIX_DIGITS = CodeFormat(
    generate=lambda: f"{secrets.randbelow(1_000_000):06d}",
    normalize=lambda typed: typed.strip(),
)
"""A Slack claim's code: six random digits."""


def _pairing_code() -> str:
    characters = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(8))
    return f"{characters[:4]}-{characters[4:]}"


PAIRING_CODE = CodeFormat(
    generate=_pairing_code,
    normalize=lambda typed: "".join(typed.split()).replace("-", "").upper(),
)
"""A Telegram pairing code: eight characters (about 40 bits) shown as XXXX-XXXX, taken with any
spaces, dashes or case."""


type Attempt = Literal["ok", "none", "expired", "wrong", "voided"]


@dataclass
class _Open:
    key: bytes
    digest: bytes
    expires_at: datetime
    wrong: int = 0


class OneTimeCode:
    """One one-time code at a time, for proving who someone is from another app."""

    def __init__(
        self,
        code_format: CodeFormat,
        clock: Callable[[], datetime],
        new_code: Callable[[], str] | None = None,
    ) -> None:
        self._format = code_format
        self._clock = clock
        self._new_code = new_code or code_format.generate
        self._open: _Open | None = None

    def _digest(self, key: bytes, typed: str) -> bytes:
        return hmac.new(key, self._format.normalize(typed).encode(), hashlib.sha256).digest()

    def start(self) -> tuple[str, datetime]:
        """A new code, replacing any earlier one: the code to show, and when it expires."""
        code = self._new_code()
        key = secrets.token_bytes(32)
        expires_at = self._clock() + timedelta(minutes=CODE_MINUTES)
        self._open = _Open(key=key, digest=self._digest(key, code), expires_at=expires_at)
        return code, expires_at

    def cancel(self) -> None:
        self._open = None

    def pending(self) -> datetime | None:
        """When the open code expires, or None when none is open."""
        if self._open is not None and self._clock() >= self._open.expires_at:
            self._open = None
        return None if self._open is None else self._open.expires_at

    def attempt(self, typed: str) -> Attempt:
        """Tries a code: right, once, for the open code; a wrong one counts against it."""
        current = self._open
        if current is None:
            return "none"
        if self._clock() >= current.expires_at:
            self._open = None
            return "expired"
        if hmac.compare_digest(self._digest(current.key, typed[:64]), current.digest):
            self._open = None
            return "ok"
        current.wrong += 1
        if current.wrong < WRONG_TRIES:
            return "wrong"
        if self._open is current:
            self._open = None
        return "voided"


def owner(db: sqlite3.Connection, surface: Surface) -> str | None:
    row = db.execute("SELECT owner_id FROM surface_owners WHERE surface = ?", (surface,)).fetchone()
    return None if row is None else row["owner_id"]


def is_owner(db: sqlite3.Connection, surface: Surface, sender_id: str | None) -> bool:
    current = owner(db, surface)
    return current is not None and sender_id is not None and sender_id == current


def set_owner(db: sqlite3.Connection, surface: Surface, owner_id: str, now: datetime) -> None:
    db.execute(
        "INSERT INTO surface_owners (surface, owner_id, claimed_at) VALUES (?, ?, ?) "
        "ON CONFLICT (surface) DO UPDATE SET owner_id = excluded.owner_id, "
        "claimed_at = excluded.claimed_at",
        (surface, owner_id, timestamp(now)),
    )


def clear_owner(db: sqlite3.Connection, surface: Surface) -> None:
    db.execute("DELETE FROM surface_owners WHERE surface = ?", (surface,))
