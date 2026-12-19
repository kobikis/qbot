"""The pairing code (ported from software-factory's `one-time-code.ts`): one at a time, kept only as
a keyed hash (a random key per code, in this process's memory), compared in constant time, good
once for `PAIRING_MINUTES`; `WRONG_TRIES` wrong tries void it, and a new one replaces it."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from qbot.deps import Clock

PAIRING_MINUTES = 10
WRONG_TRIES = 5
# Letters and digits that can't be mistaken for each other (no 0/O, 1/I/L).
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def new_code() -> str:
    """Eight random characters (about 40 bits), shown as XXXX-XXXX."""
    characters = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"{characters[:4]}-{characters[4:]}"


def normalised(typed: str) -> str:
    """A typed code with any spaces, dashes or case."""
    return "".join(typed.split()).replace("-", "").upper()


@dataclass
class _Open:
    key: bytes
    digest: bytes
    expires_at: datetime
    wrong: int = 0


class PairingCode:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._open: _Open | None = None

    def _digest(self, key: bytes, typed: str) -> bytes:
        return hmac.new(key, normalised(typed).encode(), hashlib.sha256).digest()

    def start(self, code: str | None = None) -> tuple[str, datetime]:
        """A new code, replacing any earlier one: the code to show, and when it expires."""
        code = code if code is not None else new_code()
        key = secrets.token_bytes(32)
        expires_at = self._clock() + timedelta(minutes=PAIRING_MINUTES)
        self._open = _Open(key, self._digest(key, code), expires_at)
        return code, expires_at

    def cancel(self) -> None:
        self._open = None

    def redeem(self, typed: str) -> bool:
        """True, once, for the open code. A wrong one counts against it; an expired, used or
        voided one is refused alike."""
        current = self._open
        if current is None:
            return False
        if self._clock() >= current.expires_at:
            self._open = None
            return False
        if hmac.compare_digest(self._digest(current.key, typed[:64]), current.digest):
            self._open = None
            return True
        current.wrong += 1
        if current.wrong >= WRONG_TRIES:
            self._open = None
        return False
