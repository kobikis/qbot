"""The passkey ceremonies in progress: each challenge works once, for five minutes."""

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

CEREMONY_COOKIE = "qbot_ceremony"
CEREMONY_LENGTH = timedelta(minutes=5)

Kind = Literal["register", "sign-in"]


@dataclass(frozen=True)
class Ceremony:
    kind: Kind
    challenge: bytes
    user_handle: bytes
    expires_at: datetime


class Ceremonies:
    """Held in memory: a restart only means asking for the passkey again."""

    def __init__(self) -> None:
        self._pending: dict[str, Ceremony] = {}
        self._lock = threading.Lock()

    def begin(self, kind: Kind, challenge: bytes, user_handle: bytes, now: datetime) -> str:
        ceremony_id = secrets.token_urlsafe(16)
        with self._lock:
            self._pending = {k: c for k, c in self._pending.items() if c.expires_at > now}
            self._pending[ceremony_id] = Ceremony(
                kind, challenge, user_handle, now + CEREMONY_LENGTH
            )
        return ceremony_id

    def take(self, ceremony_id: str | None, kind: Kind, now: datetime) -> Ceremony | None:
        """The ceremony, if it is still open, and closes it."""
        if ceremony_id is None:
            return None
        with self._lock:
            ceremony = self._pending.pop(ceremony_id, None)
        if ceremony is None or ceremony.kind != kind or ceremony.expires_at <= now:
            return None
        return ceremony
