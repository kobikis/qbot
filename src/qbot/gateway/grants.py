"""The keys the gateway accepts: one per running Task.

The app opens a grant when a Task starts and gives its key to the agent on stdin, nowhere else.
The key is 256 random bits, kept only as a hash here, and revoked when the Task ends. A grant
fixes what the key may touch: its Task's thread, its model, and its tool-call counts.
"""

import hashlib
import secrets
from collections import Counter
from dataclasses import dataclass, field

from qbot.agent.protocol import ModelChoice

# The most lines the gateway's tools may add under one answer, and how long each may be.
MAX_ANSWER_LINES = 10
MAX_ANSWER_LINE = 200


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@dataclass
class Grant:
    task_id: str
    thread_id: str
    model: ModelChoice
    key: str = field(repr=False)
    # Whether the Task has read something private (ADR-0004). It starts as its Conversation's;
    # the app carries it to the Conversation's next Task.
    read_private: bool = False
    calls: Counter[str] = field(default_factory=Counter[str])
    answer_lines: list[str] = field(default_factory=list[str])
    # Whether the Task started as having read something private (its Conversation had): that
    # read counts as the Owner's own data (`qbot.gateway.private_reads`).
    read_private_before: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        self.read_private_before = self.read_private

    def add_answer_line(self, line: str) -> None:
        """A line the app adds under the Task's answer ("Added 1 to-do."), from a tool's run."""
        text = " ".join(line.split())[:MAX_ANSWER_LINE]
        if text and len(self.answer_lines) < MAX_ANSWER_LINES:
            self.answer_lines.append(text)


class Grants:
    def __init__(self) -> None:
        self._by_digest: dict[str, Grant] = {}

    def issue(
        self, task_id: str, thread_id: str, model: ModelChoice, *, read_private: bool = False
    ) -> Grant:
        grant = Grant(
            task_id=task_id,
            thread_id=thread_id,
            model=model,
            key=secrets.token_hex(32),
            read_private=read_private,
        )
        self._by_digest[_digest(grant.key)] = grant
        return grant

    def find(self, key: str) -> Grant | None:
        return self._by_digest.get(_digest(key))

    def revoke(self, grant: Grant) -> None:
        self._by_digest.pop(_digest(grant.key), None)
