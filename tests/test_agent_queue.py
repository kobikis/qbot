"""The agent queue on its own (`qbot.tasks.agent_queue`), for what is hard to stage through the
app: exactly when the agent goes again, or qbot stops, while the waiting Tasks are launched.
`tests/test_agent_down.py` has the rest, as the Owner sees it."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Callable

import pytest

from qbot.agent.protocol import TaskRequest
from qbot.db import Database
from qbot.settings import Settings
from qbot.tasks.agent_queue import AgentQueue
from qbot.tasks.runner import AgentUnavailable

pytestmark = pytest.mark.anyio

DOWN = "Docker isn't running."


class Runner:
    """Can start unless `down`; the queue never runs a Task itself."""

    def __init__(self) -> None:
        self.down: str | None = None
        self.asked = 0

    async def prepare(self) -> None:
        self.asked += 1
        if self.down is not None:
            raise AgentUnavailable(self.down)

    def run(self, request: TaskRequest) -> AsyncIterator[str]:
        raise AssertionError("The queue launches Tasks; it doesn't run them.")


class Launches:
    """Records each Task launched. Its request reaches the agent at once, unless `held`."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.held = False
        self.handed: dict[str, asyncio.Event] = {}

    def __call__(self, task_id: str) -> asyncio.Event:
        self.ids.append(task_id)
        handed = self.handed[task_id] = asyncio.Event()
        if not self.held:
            handed.set()
        return handed


def _nothing_more(_: sqlite3.Connection) -> None:
    pass


@pytest.fixture
def database(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.migrate()
    return database


@pytest.fixture
def runner() -> Runner:
    return Runner()


@pytest.fixture
def launches() -> Launches:
    return Launches()


@pytest.fixture
async def queue(
    database: Database, runner: Runner, launches: Launches
) -> AsyncIterator[AgentQueue]:
    queue = AgentQueue(database=database, runner=runner, launch=launches, changed=lambda _: None)
    queue.retry_every = 0.01
    yield queue
    await asyncio.gather(*queue.stop(), return_exceptions=True)


async def _ask(database: Database, queue: AgentQueue, *task_ids: str) -> list[bool]:
    """Asks for each Task: whether it may be launched now."""
    now: list[bool] = []
    for task_id in task_ids:
        async with database.transaction() as db:
            db.execute(
                "INSERT INTO tasks (id, text, status, started_at) VALUES (?, ?, 'working', 'now')",
                (task_id, task_id),
            )
            now.append(queue.admit(db, task_id))
    return now


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not done():
            await asyncio.sleep(0.005)


async def test_waiting_tasks_launch_in_order_each_once_the_last_reached_the_agent(
    database: Database, queue: AgentQueue, runner: Runner, launches: Launches
) -> None:
    runner.down = DOWN
    assert await _ask(database, queue, "first") == [True]
    await queue.couldnt_start("first", DOWN, _nothing_more)
    assert await _ask(database, queue, "second", "third") == [False, False]
    await _until(lambda: runner.asked >= 2)
    assert (launches.ids, queue.status().waiting) == ([], 3)

    launches.held = True
    runner.down = None
    await _until(lambda: launches.ids == ["first"])
    await asyncio.sleep(0.05)
    assert launches.ids == ["first"]

    launches.held = False
    launches.handed["first"].set()
    await _until(lambda: launches.ids == ["first", "second", "third"])
    assert queue.status().model_dump() == {"state": "up", "problem": None, "waiting": 0}


async def test_an_agent_gone_again_mid_drain_is_asked_again_and_the_task_launched_again(
    database: Database, queue: AgentQueue, launches: Launches
) -> None:
    await _ask(database, queue, "first", "second")
    launches.held = True
    await queue.couldnt_start("first", DOWN, _nothing_more)
    await queue.couldnt_start("second", DOWN, _nothing_more)
    await _until(lambda: launches.ids == ["first"])

    # "first" finds the agent gone again, while the drain still waits on it.
    await queue.couldnt_start("first", DOWN, _nothing_more)
    assert queue.status().state == "down"
    launches.held = False
    launches.handed["first"].set()

    await _until(lambda: launches.ids == ["first", "second", "first"])
    await _until(lambda: queue.status().state == "up")
    assert queue.status().waiting == 0


async def test_stopping_mid_drain_leaves_the_rest_waiting_and_charges_them_nothing(
    database: Database, queue: AgentQueue, launches: Launches
) -> None:
    await _ask(database, queue, "first", "second")
    launches.held = True
    await queue.couldnt_start("first", DOWN, _nothing_more)
    await queue.couldnt_start("second", DOWN, _nothing_more)
    await _until(lambda: launches.ids == ["first"])

    await asyncio.gather(*queue.stop(), return_exceptions=True)

    assert launches.ids == ["first"]
    assert queue.status().waiting == 1
    with database.read() as db:
        assert not queue.ran_before(db, "second")
    # At the next start it only waits, and may still be stopped under once.
    async with database.transaction() as db:
        assert queue.take_back(db, "second")
        assert not queue.ran_before(db, "second")
    assert await queue.stopped("second", _nothing_more)


async def test_a_task_resumes_once_then_is_given_up_with_nothing_written(
    database: Database, queue: AgentQueue, launches: Launches
) -> None:
    await _ask(database, queue, "task")
    written: list[str] = []

    assert await queue.stopped("task", lambda _: written.append("first"))
    with database.read() as db:
        assert queue.ran_before(db, "task")
    await _until(lambda: launches.ids == ["task"])
    assert not await queue.stopped("task", lambda _: written.append("second"))

    assert written == ["first"]
    assert queue.status().waiting == 0
