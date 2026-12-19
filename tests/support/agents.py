"""Stand-ins for the agent in the app's tests."""

from collections.abc import AsyncIterator, Sequence

from qbot.agent.protocol import TaskRequest
from qbot.tasks.runner import AgentUnavailable


class LinesRunner:
    """An agent that writes these lines (well-formed or not), and remembers each request."""

    def __init__(self, lines: Sequence[str] = (), *, unavailable: str | None = None) -> None:
        self.lines = list(lines)
        self.unavailable = unavailable
        self.requests: list[TaskRequest] = []

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        if self.unavailable is not None:
            raise AgentUnavailable(self.unavailable)
        for line in self.lines:
            yield line
