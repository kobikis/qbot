"""Tasks: one request to qbot and its answer. The app starts the agent for it, reads its progress
as it comes, keeps it in the database, and tells whoever watches (the Chat page, over SSE).

A run that pauses for the Owner (a tool marked for approval, `qbot.inbox`) leaves its Task
**waiting**: its Proposals are in the Inbox, and `after_decision` starts the next run once they
are all decided. A waiting Task survives a restart: its thread is checkpointed in the app's
database.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel

from qbot.agent.protocol import (
    AnswerEvent,
    Decision,
    FailedEvent,
    ModelChoice,
    PausedEvent,
    PlanEvent,
    StepEvent,
    TaskRequest,
)
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import Gateway
from qbot.gateway.grants import MAX_ANSWER_LINES
from qbot.inbox import store as inbox
from qbot.tasks import events
from qbot.tasks.prompt import DEFAULT_MODEL, system_prompt
from qbot.tasks.runner import AgentRunner, AgentUnavailable

log = logging.getLogger("qbot.tasks")

NO_ANSWER = "qbot's agent stopped without an answer. Ask again."
RESTARTED = "qbot restarted before this Task finished. Ask again."

Status = Literal["working", "waiting", "done", "failed"]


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
    startedAt: str
    endedAt: str | None
    answer: str | None
    failure: str | None
    steps: list[Step]
    stepCount: int
    plan: list[PlanStep]
    lines: list[str]


def _view(row: Any) -> TaskView:
    return TaskView(
        id=row["id"],
        text=row["text"],
        status="waiting"
        if row["status"] == "working" and row["paused_at"] is not None
        else row["status"],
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

    def fail_unfinished(self) -> None:
        """At start: a Task the last run of the app left working can't finish now."""
        with self._database.connect() as db:
            db.execute(
                "UPDATE tasks SET status = 'failed', failure = ?, ended_at = ? "
                "WHERE status = 'working' AND paused_at IS NULL",
                (RESTARTED, timestamp(self._clock())),
            )

    def start(self, text: str) -> TaskView:
        """Starts a Task for `text` (call it on the event loop). Returns it, working."""
        task_id = uuid.uuid4().hex
        with self._database.connect() as db:
            db.execute(
                "INSERT INTO tasks (id, text, status, started_at) VALUES (?, ?, 'working', ?)",
                (task_id, text, timestamp(self._clock())),
            )
        self._spawn(task_id, text)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

    def after_decision(self, task_id: str) -> bool:
        """Continues a waiting Task once none of its Proposals waits (call it on the event loop,
        after the decision is committed). False if it isn't ready, or not waiting."""
        with self._database.connect() as db:
            row = db.execute(
                "SELECT text FROM tasks WHERE id = ? AND status = 'working' "
                "AND paused_at IS NOT NULL",
                (task_id,),
            ).fetchone()
            decisions = None if row is None else inbox.decisions(db, task_id)
            if row is None or decisions is None:
                return False
            changed = db.execute(
                "UPDATE tasks SET paused_at = NULL WHERE id = ? AND paused_at IS NOT NULL",
                (task_id,),
            ).rowcount
        if changed == 0:
            return False
        self._spawn(task_id, row["text"], decisions)
        return True

    def _spawn(
        self, task_id: str, text: str, decisions: dict[str, list[Decision]] | None = None
    ) -> None:
        job = asyncio.get_running_loop().create_task(self._run(task_id, text, decisions))
        self._running.add(job)
        job.add_done_callback(self._running.discard)

    def get(self, task_id: str) -> TaskView | None:
        with self._database.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return None if row is None else _view(row)

    def recent(self, limit: int = 50) -> list[TaskView]:
        """The latest Tasks, oldest first, as the chat shows them."""
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT * FROM (SELECT rowid AS seq, * FROM tasks "
                "ORDER BY started_at DESC, seq DESC LIMIT ?) ORDER BY started_at, seq",
                (limit,),
            ).fetchall()
        return [_view(row) for row in rows]

    async def watch(self, task_id: str) -> AsyncIterator[TaskView]:
        """The Task now, then again each time it changes, until it ends."""
        while True:
            changed = self._changed.setdefault(task_id, asyncio.Event())
            view = self.get(task_id)
            if view is None:
                return
            yield view
            if view.status != "working":
                return
            await changed.wait()

    async def aclose(self) -> None:
        for job in list(self._running):
            job.cancel()
        await asyncio.gather(*self._running, return_exceptions=True)

    def _update(self, task_id: str, sql: str, params: tuple[Any, ...]) -> None:
        with self._database.connect() as db:
            db.execute(f"UPDATE tasks SET {sql} WHERE id = ?", (*params, task_id))  # noqa: S608
        changed = self._changed.pop(task_id, None)
        if changed is not None:
            changed.set()

    def _end(self, task_id: str, *, answer: str | None, failure: str | None, lines: list[str]):
        status = "done" if answer is not None else "failed"
        self._update(
            task_id,
            "status = ?, answer = ?, failure = ?, lines = ?, ended_at = ?",
            (status, answer, failure, json.dumps(lines), timestamp(self._clock())),
        )

    def _pause(self, task_id: str, thread_id: str, paused: PausedEvent, lines: list[str]) -> bool:
        """Puts the run's paused calls in the Inbox. True if any waits for the Owner (the Task
        waits), False if the app refused them all (the thread resumes at once)."""
        with self._database.connect() as db:
            waiting = inbox.open_pause(
                db,
                task_id=task_id,
                thread_id=thread_id,
                paused=paused,
                tools=self._gateway.tools,
                clock=self._clock,
            )
            db.execute(
                "UPDATE tasks SET paused_at = ?, lines = ? WHERE id = ?",
                (timestamp(self._clock()) if waiting else None, json.dumps(lines), task_id),
            )
        changed = self._changed.pop(task_id, None)
        if changed is not None:
            changed.set()
        return waiting > 0

    async def _run(
        self, task_id: str, text: str, decisions: dict[str, list[Decision]] | None = None
    ) -> None:
        thread_id = task_id
        grant = self._gateway.open(task_id, thread_id, self._model)
        answer: str | None = None
        failure: str | None = None
        paused: PausedEvent | None = None
        steps: list[dict[str, str]] = []
        step_count = 0
        earlier_lines: list[str] = []
        if decisions is not None:
            before = self.get(task_id)
            if before is not None:
                steps = [step.model_dump() for step in before.steps]
                step_count = before.stepCount
                earlier_lines = before.lines
        try:
            request = TaskRequest(
                task_id=task_id,
                thread_id=thread_id,
                text=text,
                system_prompt=system_prompt(self._clock()),
                model=self._model,
                key=grant.key,
                decisions=decisions,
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
                        self._update(
                            task_id, "steps = ?, step_count = ?", (json.dumps(steps), step_count)
                        )
                    case PlanEvent(items=items):
                        plan = events.plan_items([(i.text, i.status) for i in items])
                        self._update(task_id, "plan = ?", (json.dumps(plan),))
                    case AnswerEvent(text=answer_text):
                        answer = events.answer_text(answer_text) or None
                        if answer is None:
                            failure = NO_ANSWER
                    case FailedEvent(reason=reason):
                        failure = events.one_line(reason, events.REASON_LIMIT) or NO_ANSWER
                    case PausedEvent():
                        paused = event
        except AgentUnavailable as unavailable:
            failure = str(unavailable)
        except asyncio.CancelledError:
            lines = [*earlier_lines, *grant.answer_lines][:MAX_ANSWER_LINES]
            self._end(task_id, answer=None, failure=RESTARTED, lines=lines)
            raise
        except Exception:
            log.exception("Task %s: the agent's run failed", task_id)
            failure = NO_ANSWER
        finally:
            self._gateway.close(grant)
        lines = [*earlier_lines, *grant.answer_lines][:MAX_ANSWER_LINES]
        if paused is not None and failure is None:
            try:
                if self._pause(task_id, thread_id, paused, lines):
                    return
            except inbox.MalformedPause as malformed:
                failure = str(malformed)
            else:
                self._spawn(task_id, text, self._decided(task_id))
                return
        if answer is None and failure is None:
            failure = NO_ANSWER
        self._end(task_id, answer=answer, failure=failure, lines=lines)

    def _decided(self, task_id: str) -> dict[str, list[Decision]]:
        with self._database.connect() as db:
            decisions = inbox.decisions(db, task_id)
        if decisions is None:
            raise LookupError(task_id)
        return decisions
