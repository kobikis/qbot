"""A container started ahead of the next Task. Starting one and importing the agent's code takes
about 3 seconds, which the Owner used to wait on every Task.

It is the very container a Task would get (`qbot.container.spec`), stopped where the agent reads
its `TaskRequest`: it holds no key, no words of the Owner's and no Task until one takes it. Each
is taken once and runs that one Task, so Tasks still never share a container (ADR-0001).

A spare is thrown away, never used, once it has exited, runs older code than the app's, or has
waited `MAX_AGE`: by the wall clock, so one that slept with the Mac isn't trusted to answer. The
Task then starts its own container, as it would with no spare.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from qbot.container.docker import AgentProcess

log = logging.getLogger("qbot.container")

MAX_AGE = 30 * 60.0
CHECK_EVERY = 60.0


@dataclass(frozen=True)
class Spare:
    name: str
    process: AgentProcess
    code: str
    started: float = field(default_factory=time.time)


class SpareContainers:
    """Keeps one spare ready from `start` to `aclose`. `make` starts the container it is given an
    id for, once the agent can start, or raises."""

    def __init__(
        self,
        *,
        make: Callable[[str], Awaitable[Spare]],
        docker: Callable[[Sequence[str]], Awaitable[str]],
        code_hash: Callable[[], str],
        max_age: float = MAX_AGE,
        check_every: float = CHECK_EVERY,
    ) -> None:
        self._make = make
        self._docker = docker
        self._code_hash = code_hash
        self._max_age = max_age
        self._check_every = check_every
        self._spare: Spare | None = None
        self._wanted = asyncio.Event()
        self._job: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._job is None:
            self._job = asyncio.create_task(self._keep())

    def refill(self) -> None:
        """Looks at once whether a spare is needed, not at the next check."""
        self._wanted.set()

    async def take(self) -> Spare | None:
        """The spare, now the caller's alone, or None when there is no good one."""
        spare, self._spare = self._spare, None
        if spare is not None and not self._good(spare):
            await self.discard(spare)
            return None
        return spare

    async def discard(self, spare: Spare) -> None:
        spare.process.kill()
        with contextlib.suppress(Exception):
            await self._docker(["rm", "-f", spare.name])

    async def aclose(self) -> None:
        if self._job is not None:
            self._job.cancel()
            await asyncio.gather(self._job, return_exceptions=True)
            self._job = None
        spare, self._spare = self._spare, None
        if spare is not None:
            await self.discard(spare)

    def _good(self, spare: Spare) -> bool:
        return (
            spare.process.returncode is None
            and 0 <= time.time() - spare.started < self._max_age
            and spare.code == self._code_hash()
        )

    async def _keep(self) -> None:
        while True:
            self._wanted.clear()
            try:
                if self._spare is not None and not self._good(self._spare):
                    spare, self._spare = self._spare, None
                    await self.discard(spare)
                if self._spare is None:
                    self._spare = await self._make(uuid.uuid4().hex)
            except Exception as error:
                # Docker is down, say: a Task will say so to the Owner, and this tries again.
                log.info("No spare agent container for now: %s", type(error).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wanted.wait(), self._check_every)
