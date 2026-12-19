"""Tasks: one request to qbot and its answer. The app starts the agent for it, reads its progress
as it comes, keeps it in the database, and tells whoever watches (the Chat page, over SSE).

**When the agent is down** (qbot#6, decision Q25b):
- If the agent can't start (`AgentUnavailable`: Docker isn't running, the image is missing…), the
  Task waits in the queue ("queued", with the `WAITING` words) and so does every Task asked after
  it. The app asks the runner (`PreparedRunner.prepare`) every `retry_every` seconds until it can
  start, then runs the queue in the order the Tasks were asked.
- If the agent stops under a Task (its lines end with no answer and no failure: a killed or
  crashed container), the app restarts it and the Task resumes once from its last checkpoint
  (`TaskRequest.resume`); new Tasks queue meanwhile. If it stops again, the Task fails with
  `STOPPED_TWICE`.
- A Task left working when the app itself stopped resumes when it starts, and that counts as a
  stop. Shutting the app down cleanly puts its running Tasks back in the queue instead.
- Schedule runs and Watches that ask qbot start Tasks here, so they queue the same way.

**Waiting for the Owner** (qbot#8): a run that pauses before a tool marked for approval
(`qbot.inbox`) leaves its Task "waiting": its Proposals are in the Inbox and no run is under way.
`after_decision` starts (or queues) the next run once they are all decided, with the decisions
(`TaskRequest.decisions`). A waiting Task survives a restart: its thread is checkpointed in the
app's database, and `recover_unfinished` leaves it alone.
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from pydantic import BaseModel

from qbot.agent.protocol import (
    AnswerEvent,
    Decision,
    FailedEvent,
    MessageFile,
    ModelChoice,
    PausedEvent,
    PlanEvent,
    StepEvent,
    TaskRequest,
)
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import Gateway
from qbot.inbox import store as inbox
from qbot.tasks import events
from qbot.tasks.ended import task_ended
from qbot.tasks.prompt import DEFAULT_MODEL, area_prompt_parts, system_prompt
from qbot.tasks.runner import AgentRunner, AgentUnavailable, PreparedRunner

log = logging.getLogger("qbot.tasks")

NO_ANSWER = "qbot's agent stopped without an answer. Ask again."
WAITING = "qbot's agent is restarting; I'll answer as soon as it's back."
STOPPED_TWICE = "Couldn't finish: qbot's agent stopped twice. Ask again."
# How often the app asks whether the agent can start again, while it can't.
RETRY_EVERY = 5.0

Status = Literal["queued", "working", "waiting", "done", "failed"]
AgentState = Literal["up", "restarting", "down"]


class Step(BaseModel):
    at: str
    text: str


class PlanStep(BaseModel):
    text: str
    status: Literal["pending", "in_progress", "completed"]


class TaskView(BaseModel):
    id: str
    text: str
    status: Status
    notice: str | None
    startedAt: str
    endedAt: str | None
    answer: str | None
    failure: str | None
    steps: list[Step]
    stepCount: int
    plan: list[PlanStep]
    lines: list[str]


class AgentStatus(BaseModel):
    """Whether the agent can run Tasks now: the UI's banner. `problem` says why it can't, in the
    Owner's words, while it is down; `waiting` is how many Tasks wait for it."""

    state: AgentState
    problem: str | None
    waiting: int


_VIEW_SQL = (
    "SELECT t.rowid AS seq, t.*, COALESCE(r.waiting, 0) AS waiting "
    "FROM tasks t LEFT JOIN task_agent_runs r ON r.task_id = t.id"
)


def _view(row: Any) -> TaskView:
    paused = row["status"] == "working" and row["paused_at"] is not None
    queued = row["status"] == "working" and not paused and bool(row["waiting"])
    return TaskView(
        id=row["id"],
        text=row["text"],
        status="waiting" if paused else "queued" if queued else row["status"],
        notice=WAITING if queued else None,
        startedAt=row["started_at"],
        endedAt=row["ended_at"],
        answer=row["answer"],
        failure=row["failure"],
        steps=json.loads(row["steps"]),
        stepCount=row["step_count"],
        plan=json.loads(row["plan"]),
        lines=json.loads(row["lines"]),
    )


class TaskService:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        gateway: Gateway,
        runner: AgentRunner,
        model: ModelChoice | None = None,
    ) -> None:
        self._database = database
        self._clock = clock
        self._gateway = gateway
        self._runner = runner
        self._model = model or ModelChoice(provider="anthropic", name=DEFAULT_MODEL)
        self._changed: dict[str, asyncio.Event] = {}
        self._running: set[asyncio.Task[None]] = set()
        self._calls: dict[str, Counter[str]] = {}
        # Each Task's message files, in memory only, until it ends (qbot.tasks.files).
        self._files: dict[str, list[MessageFile]] = {}
        self._state: AgentState = "up"
        self._problem: str | None = None
        self._recovery: asyncio.Task[None] | None = None
        self.retry_every = RETRY_EVERY

    def recover_unfinished(self) -> None:
        """At start (`begin` calls it, in a worker thread), for the Tasks the last run of the app
        left working: one that was running counts a stop of the agent and waits to resume (or
        fails, if it had stopped before); one that was queued stays queued."""
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT t.id, COALESCE(r.stops, 0) AS stops, COALESCE(r.waiting, 0) AS waiting "
                "FROM tasks t LEFT JOIN task_agent_runs r ON r.task_id = t.id "
                "WHERE t.status = 'working' AND t.paused_at IS NULL"
            ).fetchall()
            for row in rows:
                if row["waiting"]:
                    continue
                if row["stops"] >= 1:
                    db.execute(
                        "UPDATE tasks SET status = 'failed', failure = ?, ended_at = ? "
                        "WHERE id = ?",
                        (STOPPED_TWICE, timestamp(self._clock()), row["id"]),
                    )
                    continue
                db.execute(
                    "INSERT INTO task_agent_runs (task_id, runs, stops, waiting) "
                    "VALUES (?, 1, 1, 1) ON CONFLICT (task_id) "
                    "DO UPDATE SET runs = MAX(runs, 1), stops = stops + 1, waiting = 1",
                    (row["id"],),
                )
            waiting = db.execute("SELECT 1 FROM task_agent_runs WHERE waiting = 1").fetchone()
        if waiting is not None:
            self._state = "restarting"

    async def begin(self) -> None:
        """As the app starts serving: takes up the Tasks the last run left (`recover_unfinished`),
        checks the agent can start, so the banner says so if it can't, and runs those that wait."""
        await asyncio.to_thread(self.recover_unfinished)
        self._recover(wait_first=False)

    async def start(
        self,
        text: str,
        files: list[MessageFile] | None = None,
        *,
        then: Callable[[sqlite3.Connection, str], None] | None = None,
    ) -> TaskView:
        """Starts a Task for `text`. Returns it, working, or queued while the agent is down.

        `files`, the message's Attachments, go to this Task's agent only and are kept in memory
        only, never stored: a Task resumed after qbot restarts has lost them (its Conversation
        still names them). `then(db, task_id)` writes what goes with the Task (the Schedule it is
        a run of, say) in the same transaction, so it is there before the Task's run begins."""
        task_id = uuid.uuid4().hex
        waits = self._state != "up"
        async with self._database.transaction() as db:
            db.execute(
                "INSERT INTO tasks (id, text, status, started_at) VALUES (?, ?, 'working', ?)",
                (task_id, text, timestamp(self._clock())),
            )
            db.execute(
                "INSERT INTO task_agent_runs (task_id, waiting) VALUES (?, ?)",
                (task_id, int(waits)),
            )
            if then is not None:
                then(db, task_id)
        if files:
            self._files[task_id] = files
        if not waits:
            self._launch(task_id)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

    async def after_decision(self, task_id: str) -> bool:
        """Continues a waiting Task once none of its Proposals waits (after the decision is
        committed): runs it, or queues it while the agent is down. False if it isn't ready, or
        not waiting."""
        waits = self._state != "up"
        async with self._database.transaction() as db:
            if inbox.decisions(db, task_id) is None:
                return False
            changed = db.execute(
                "UPDATE tasks SET paused_at = NULL WHERE id = ? AND status = 'working' "
                "AND paused_at IS NOT NULL",
                (task_id,),
            ).rowcount
            if changed:
                db.execute(
                    "UPDATE task_agent_runs SET waiting = ? WHERE task_id = ?",
                    (int(waits), task_id),
                )
        if not changed:
            return False
        if not waits:
            self._launch(task_id)
        self._notify(task_id)
        return True

    def get(self, task_id: str) -> TaskView | None:
        with self._database.read() as db:
            row = db.execute(f"{_VIEW_SQL} WHERE t.id = ?", (task_id,)).fetchone()
        return None if row is None else _view(row)

    def recent(self, limit: int = 50) -> list[TaskView]:
        """The latest Tasks, oldest first, as the chat shows them."""
        with self._database.read() as db:
            rows = db.execute(
                f"SELECT * FROM ({_VIEW_SQL} ORDER BY t.started_at DESC, seq DESC LIMIT ?) "  # noqa: S608
                "ORDER BY started_at, seq",
                (limit,),
            ).fetchall()
        return [_view(row) for row in rows]

    def agent_status(self) -> AgentStatus:
        with self._database.read() as db:
            waiting = db.execute(
                "SELECT COUNT(*) FROM task_agent_runs r JOIN tasks t ON t.id = r.task_id "
                "WHERE r.waiting = 1 AND t.status = 'working'"
            ).fetchone()[0]
        return AgentStatus(state=self._state, problem=self._problem, waiting=waiting)

    async def watch(self, task_id: str) -> AsyncIterator[TaskView]:
        """The Task now, then again each time it changes, until it ends."""
        while True:
            changed = self._changed.setdefault(task_id, asyncio.Event())
            view = self.get(task_id)
            if view is None:
                return
            yield view
            if view.status not in ("queued", "working"):
                return
            await changed.wait()

    async def aclose(self) -> None:
        jobs = [*self._running, *([self._recovery] if self._recovery is not None else [])]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def _notify(self, task_id: str) -> None:
        changed = self._changed.pop(task_id, None)
        if changed is not None:
            changed.set()

    async def _update(self, task_id: str, sql: str, params: tuple[Any, ...]) -> None:
        async with self._database.transaction() as db:
            db.execute(f"UPDATE tasks SET {sql} WHERE id = ?", (*params, task_id))  # noqa: S608
        self._notify(task_id)

    async def _end(
        self, task_id: str, *, answer: str | None, failure: str | None, lines: list[str]
    ) -> None:
        status = "done" if answer is not None else "failed"
        self._calls.pop(task_id, None)
        self._files.pop(task_id, None)
        await self._update(
            task_id,
            "status = ?, answer = ?, failure = ?, lines = ?, ended_at = ?",
            (status, answer, failure, json.dumps(lines), timestamp(self._clock())),
        )
        await task_ended(self._database, self._clock(), task_id, status)

    async def _requeue(self, task_id: str, *, ran: bool, stopped: bool, lines: list[str]) -> None:
        """Back in the queue: the agent couldn't start (`ran` False), stopped under it, or the
        app is shutting down."""
        async with self._database.transaction() as db:
            db.execute("UPDATE tasks SET lines = ? WHERE id = ?", (json.dumps(lines), task_id))
            db.execute(
                "UPDATE task_agent_runs SET waiting = 1, runs = runs + ?, stops = stops + ? "
                "WHERE task_id = ?",
                (int(ran), int(stopped), task_id),
            )
        self._notify(task_id)

    async def _pause(self, task_id: str, paused: PausedEvent, lines: list[str]) -> bool:
        """Puts the run's paused calls in the Inbox. True if any waits for the Owner (the Task
        waits), False if the app refused them all (the thread goes on at once)."""
        async with self._database.transaction() as db:
            waiting = inbox.open_pause(
                db,
                task_id=task_id,
                thread_id=task_id,
                paused=paused,
                tools=self._gateway.tools,
                clock=self._clock,
            )
            db.execute(
                "UPDATE tasks SET paused_at = ?, lines = ? WHERE id = ?",
                (timestamp(self._clock()) if waiting else None, json.dumps(lines), task_id),
            )
        self._notify(task_id)
        return waiting > 0

    def _launch(self, task_id: str) -> None:
        job = asyncio.get_running_loop().create_task(self._run(task_id))
        self._running.add(job)
        job.add_done_callback(self._running.discard)

    # The agent's health: up, restarting after it stopped, or down saying why.

    def _agent_stopped(self) -> None:
        if self._state == "up":
            self._state = "restarting"
        self._recover(wait_first=False)

    def _agent_unavailable(self, problem: str) -> None:
        self._state, self._problem = "down", problem
        self._recover(wait_first=True)

    def _recover(self, *, wait_first: bool) -> None:
        if self._recovery is not None and not self._recovery.done():
            return
        self._recovery = asyncio.get_running_loop().create_task(
            self._recover_then_drain(wait_first)
        )

    async def _recover_then_drain(self, wait_first: bool) -> None:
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
        """Runs every waiting Task, in the order they were asked."""
        async with self._database.transaction() as db:
            rows = db.execute(
                "SELECT t.id FROM tasks t JOIN task_agent_runs r ON r.task_id = t.id "
                "WHERE r.waiting = 1 AND t.status = 'working' ORDER BY t.started_at, t.rowid"
            ).fetchall()
            db.execute("UPDATE task_agent_runs SET waiting = 0 WHERE waiting = 1")
        for row in rows:
            self._launch(row["id"])
            self._notify(row["id"])

    async def _run(self, task_id: str) -> None:
        """One run of the agent for the Task: to its end, or back into the queue."""
        with self._database.read() as db:
            row = db.execute(
                "SELECT t.text, t.steps, t.step_count, t.lines, r.runs, r.stops "
                "FROM tasks t JOIN task_agent_runs r ON r.task_id = t.id WHERE t.id = ?",
                (task_id,),
            ).fetchone()
            # The Owner's decisions on the latest pause, once all are made (else None).
            decisions: dict[str, list[Decision]] | None = inbox.decisions(db, task_id)
        grant = self._gateway.open(task_id, task_id, self._model)
        # A resumed run goes on with what the last one did: its tool-call counts, its lines.
        grant.calls.update(self._calls.get(task_id, Counter[str]()))
        for line in json.loads(row["lines"]):
            grant.add_answer_line(line)
        answer: str | None = None
        failure: str | None = None
        unavailable: str | None = None
        paused: PausedEvent | None = None
        steps: list[dict[str, str]] = json.loads(row["steps"])
        step_count: int = row["step_count"]
        try:
            request = TaskRequest(
                task_id=task_id,
                thread_id=task_id,
                text=row["text"],
                system_prompt=system_prompt(
                    self._clock(), area_prompt_parts(self._database, task_id)
                ),
                model=self._model,
                key=grant.key,
                resume=row["runs"] > 0,
                decisions=decisions,
                files=self._files.get(task_id, []),
            )
            async for line in self._runner.run(request):
                event = events.parse_event(line)
                if event is None or answer is not None or failure is not None or paused:
                    continue
                match event:
                    case StepEvent(tool=tool):
                        words = events.step_words(tool, self._gateway.tools.steps())
                        steps = [*steps, {"at": timestamp(self._clock()), "text": words}]
                        steps = steps[-events.STEPS_KEPT :]
                        step_count += 1
                        await self._update(
                            task_id, "steps = ?, step_count = ?", (json.dumps(steps), step_count)
                        )
                    case PlanEvent(items=items):
                        plan = events.plan_items([(i.text, i.status) for i in items])
                        await self._update(task_id, "plan = ?", (json.dumps(plan),))
                    case AnswerEvent(text=answer_text):
                        answer = events.answer_text(answer_text) or None
                        if answer is None:
                            failure = NO_ANSWER
                    case FailedEvent(reason=reason):
                        failure = events.one_line(reason, events.REASON_LIMIT) or NO_ANSWER
                    case PausedEvent():
                        paused = event
        except AgentUnavailable as error:
            unavailable = str(error)
        except asyncio.CancelledError:
            # The app is shutting down: the Task waits for its next start, its stop not counted.
            self._gateway.close(grant)
            await self._requeue(task_id, ran=True, stopped=False, lines=list(grant.answer_lines))
            raise
        except Exception:
            log.exception("Task %s: the agent's run failed", task_id)
        self._gateway.close(grant)
        self._calls[task_id] = grant.calls
        lines = list(grant.answer_lines)
        if paused is not None:
            try:
                if not await self._pause(task_id, paused, lines):
                    self._launch(task_id)  # Nothing for the Owner: go on with the refusals.
                return
            except inbox.MalformedPause as malformed:
                failure = str(malformed)
        if answer is not None or failure is not None:
            await self._end(task_id, answer=answer, failure=failure, lines=lines)
        elif unavailable is not None:
            await self._requeue(task_id, ran=False, stopped=False, lines=lines)
            self._agent_unavailable(unavailable)
        elif row["stops"] >= 1:
            await self._end(task_id, answer=None, failure=STOPPED_TWICE, lines=lines)
        else:
            log.warning("Task %s: qbot's agent stopped under it; it resumes once", task_id)
            await self._requeue(task_id, ran=True, stopped=True, lines=lines)
            self._agent_stopped()
