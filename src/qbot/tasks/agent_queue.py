"""Whether qbot's agent can run now, and the Tasks that wait for it while it can't (qbot#6,
decision Q25b). `TaskService` says what happened to a run; the queue decides what comes next.

- **The agent can't start** (`AgentUnavailable`: Docker isn't running, the image is missing…): the
  Task waits, and so does every Task asked after it. The queue asks the runner
  (`PreparedRunner.prepare`) every `retry_every` seconds until it can start, then launches the
  waiting Tasks in the order they were asked, each once the last one's request reached the agent.
- **The agent stopped under a Task:** the Task waits and resumes, once. The second time, `stopped`
  says to give up, and `TaskService` fails it. A Task left running when qbot itself went counts as
  a stop too (`take_back`); one put back as qbot shuts down cleanly (`put_back`) doesn't.

What it keeps of each Task is in `task_agent_runs`, which nothing else writes. A write that goes
with it (the Task's own row, say) goes in the same transaction: a caller's `db`, or `also`."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from qbot.db import Database
from qbot.tasks.runner import AgentRunner, AgentUnavailable, PreparedRunner

log = logging.getLogger("qbot.tasks")

# How often the app asks whether the agent can start again, while it can't.
RETRY_EVERY = 5.0

type AgentState = Literal["up", "restarting", "down"]
type Write = Callable[[sqlite3.Connection], None]


class AgentStatus(BaseModel):
    """Whether the agent can run Tasks now: the UI's banner. `problem` says why it can't, in the
    Owner's words, while it is down; `waiting` is how many Tasks wait for it."""

    state: AgentState
    problem: str | None
    waiting: int


class AgentQueue:
    def __init__(
        self,
        *,
        database: Database,
        runner: AgentRunner,
        launch: Callable[[str], asyncio.Event],
        changed: Callable[[str], None],
    ) -> None:
        """`launch(task_id)` starts a run of the Task and gives an event, set once its request is
        with the agent (or the run ended before that). `changed(task_id)`: the Task waits now, or
        waits no more."""
        self._database = database
        self._runner = runner
        self._launch = launch
        self._changed = changed
        self._state: AgentState = "up"
        self._problem: str | None = None
        self._recovery: asyncio.Task[None] | None = None
        # Asked for again while a recovery runs (its wait_first): it goes round once more.
        self._recover_again: bool | None = None
        self.retry_every = RETRY_EVERY

    def status(self) -> AgentStatus:
        with self._database.read() as db:
            waiting = db.execute(
                "SELECT COUNT(*) FROM task_agent_runs r JOIN tasks t ON t.id = r.task_id "
                "WHERE r.waiting = 1 AND t.status = 'working'"
            ).fetchone()[0]
        return AgentStatus(state=self._state, problem=self._problem, waiting=waiting)

    # --- Starting a run: now, or once the agent is back ---

    def admit(self, db: sqlite3.Connection, task_id: str) -> bool:
        """A new Task: True to launch it now (once `db` is committed), False if it waits here."""
        waits = self._state != "up"
        db.execute(
            "INSERT INTO task_agent_runs (task_id, waiting) VALUES (?, ?)", (task_id, int(waits))
        )
        return not waits

    def readmit(self, db: sqlite3.Connection, task_id: str) -> bool:
        """A Task that waited for the Owner and may go on: as `admit`."""
        waits = self._state != "up"
        db.execute(
            "UPDATE task_agent_runs SET waiting = ? WHERE task_id = ?", (int(waits), task_id)
        )
        return not waits

    @staticmethod
    def ran_before(db: sqlite3.Connection, task_id: str) -> bool:
        """The Task's next run resumes an earlier one, from its last checkpoint."""
        row = db.execute(
            "SELECT runs FROM task_agent_runs WHERE task_id = ?", (task_id,)
        ).fetchone()
        return row is not None and row["runs"] > 0

    # --- What became of a run ---

    async def stopped(self, task_id: str, also: Write) -> bool:
        """The agent stopped under the Task. True if it waits to resume (`also` written with it);
        False, changing nothing, if it stopped before: the Task is to be given up."""
        with self._database.read() as db:
            if self._stops(db, task_id) >= 1:
                return False
        log.warning("Task %s: qbot's agent stopped under it; it resumes once", task_id)
        await self._wait_again(task_id, also, ran=True, stopped=True)
        if self._state == "up":
            self._state = "restarting"
        self._recover(wait_first=False)
        return True

    async def couldnt_start(self, task_id: str, problem: str, also: Write) -> None:
        """The agent couldn't start for the Task, which waits until it can."""
        await self._wait_again(task_id, also, ran=False, stopped=False)
        self._state, self._problem = "down", problem
        self._recover(wait_first=True)

    async def put_back(self, task_id: str, also: Write) -> None:
        """qbot is shutting down under the Task: it resumes at the next start, not charged a
        stop."""
        await self._wait_again(task_id, also, ran=True, stopped=False)

    async def _wait_again(self, task_id: str, also: Write, *, ran: bool, stopped: bool) -> None:
        async with self._database.transaction() as db:
            also(db)
            db.execute(
                "UPDATE task_agent_runs SET waiting = 1, runs = runs + ?, stops = stops + ? "
                "WHERE task_id = ?",
                (int(ran), int(stopped), task_id),
            )
        self._changed(task_id)

    @staticmethod
    def _stops(db: sqlite3.Connection, task_id: str) -> int:
        row = db.execute(
            "SELECT stops FROM task_agent_runs WHERE task_id = ?", (task_id,)
        ).fetchone()
        return 0 if row is None else row["stops"]

    # --- As qbot starts and stops ---

    def take_back(self, db: sqlite3.Connection, task_id: str) -> bool:
        """At start, a Task the last run of qbot left unfinished. One that waited here still does;
        one that was running is charged a stop and waits to resume. False if it had stopped
        before: it is to be given up."""
        row = db.execute(
            "SELECT waiting FROM task_agent_runs WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None or not row["waiting"]:
            if self._stops(db, task_id) >= 1:
                return False
            db.execute(
                "INSERT INTO task_agent_runs (task_id, runs, stops, waiting) "
                "VALUES (?, 1, 1, 1) ON CONFLICT (task_id) "
                "DO UPDATE SET runs = MAX(runs, 1), stops = stops + 1, waiting = 1",
                (task_id,),
            )
        self._state = "restarting"
        return True

    def begin(self) -> None:
        """Checks the agent can start, so the banner says so if it can't, and launches the Tasks
        that wait."""
        self._recover(wait_first=False)

    def stop(self) -> list[asyncio.Task[None]]:
        """Cancels the recovery under way, if any, and gives it to wait for."""
        if self._recovery is None:
            return []
        self._recovery.cancel()
        return [self._recovery]

    # --- Getting the agent back ---

    def _recover(self, *, wait_first: bool) -> None:
        if self._recovery is not None and not self._recovery.done():
            # The agent went again while the queue drained: once through, it starts over.
            self._recover_again = wait_first and self._recover_again is not False
            return
        self._recover_again = None
        self._recovery = asyncio.get_running_loop().create_task(
            self._recover_then_drain(wait_first)
        )

    async def _recover_then_drain(self, wait_first: bool) -> None:
        while True:
            await self._recover_once(wait_first)
            if self._recover_again is None:
                return
            wait_first, self._recover_again = self._recover_again, None

    async def _recover_once(self, wait_first: bool) -> None:
        if wait_first:
            await asyncio.sleep(self.retry_every)
        while True:
            try:
                if isinstance(self._runner, PreparedRunner):
                    await self._runner.prepare()
                break
            except AgentUnavailable as unavailable:
                self._state, self._problem = "down", str(unavailable)
            except Exception as error:
                log.exception("Couldn't check qbot's agent can start")
                self._state = "down"
                self._problem = f"qbot's agent can't start ({type(error).__name__})."
            await asyncio.sleep(self.retry_every)
        self._state, self._problem = "up", None
        await self._drain()

    async def _drain(self) -> None:
        """Launches every waiting Task, in the order they were asked. Each stops waiting as it is
        launched, so one qbot stops before reaching still waits (and isn't charged a stop)."""
        with self._database.read() as db:
            rows = db.execute(
                "SELECT t.id FROM tasks t JOIN task_agent_runs r ON r.task_id = t.id "
                "WHERE r.waiting = 1 AND t.status = 'working' ORDER BY t.started_at, t.rowid"
            ).fetchall()
        for row in rows:
            async with self._database.transaction() as db:
                taken = db.execute(
                    "UPDATE task_agent_runs SET waiting = 0 WHERE task_id = ? AND waiting = 1",
                    (row["id"],),
                ).rowcount
            if not taken:
                continue  # Launched meanwhile.
            handed = self._launch(row["id"])
            self._changed(row["id"])
            # In order: the next one starts once this one's request has reached the agent.
            await handed.wait()
