"""The keys the gateway accepts: one per running Task.

The app opens a grant when a Task starts and gives its key to the agent on stdin, nowhere else.
The key is 256 random bits, kept only as a hash here, and revoked when the Task ends. A grant
fixes what the key may touch: its Task's thread, its model and its Subagents' (and on Ollama, where
Ollama is), its tool-call counts, and on Claude its budget, held against the usage the gateway
counted.
"""

import hashlib
import secrets
from collections import Counter
from dataclasses import dataclass, field

from qbot.agent.protocol import ModelChoice
from qbot.gateway.usage import Usage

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
    # The model its Subagents run on, when that isn't the Task's own (ADR-0006).
    subagent_model: ModelChoice | None = None
    # Whether the Task has read something private (ADR-0004). It starts as its Conversation's;
    # the app carries it to the Conversation's next Task.
    read_private: bool = False
    calls: Counter[str] = field(default_factory=Counter[str])
    answer_lines: list[str] = field(default_factory=list[str])
    # Each Task stops at this estimated cost (Claude only); None means no budget (Ollama: free).
    budget_usd: float | None = None
    # Set when the budget is what is left of the month's limit for Claude: that limit.
    monthly_limit_usd: float | None = None
    # Where Ollama is, for a Task on Ollama: set by the app, never by the agent.
    ollama_base: str | None = None
    usage: Usage = field(default_factory=Usage)
    # Set when the gateway refused a model call because the budget was spent.
    budget_stopped: bool = False
    # Whether the Task started as having read something private (its Conversation had): that
    # read counts as the Owner's own data (`qbot.gateway.private_reads`).
    read_private_before: bool = field(init=False, default=False)

    @property
    def model_names(self) -> list[str]:
        """The models the Task may call: its own, and its Subagents' if that is another."""
        return [m.name for m in (self.model, self.subagent_model) if m is not None]

    @property
    def budget_spent(self) -> bool:
        return self.budget_usd is not None and self.usage.usd >= self.budget_usd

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
        self,
        task_id: str,
        thread_id: str,
        model: ModelChoice,
        *,
        subagent_model: ModelChoice | None = None,
        budget_usd: float | None = None,
        monthly_limit_usd: float | None = None,
        ollama_base: str | None = None,
        read_private: bool = False,
    ) -> Grant:
        grant = Grant(
            task_id=task_id,
            thread_id=thread_id,
            model=model,
            key=secrets.token_hex(32),
            subagent_model=subagent_model,
            budget_usd=budget_usd,
            monthly_limit_usd=monthly_limit_usd,
            ollama_base=ollama_base,
            read_private=read_private,
        )
        self._by_digest[_digest(grant.key)] = grant
        return grant

    def find(self, key: str) -> Grant | None:
        return self._by_digest.get(_digest(key))

    def revoke(self, grant: Grant) -> None:
        self._by_digest.pop(_digest(grant.key), None)
