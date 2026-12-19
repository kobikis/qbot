"""Tasks: one request to qbot and its answer. The app starts the agent for it, reads its progress
as it comes, keeps it in the database, and tells whoever watches (the Chat page, over SSE).
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from qbot.agent.protocol import (
    AnswerEvent,
    FailedEvent,
    PlanEvent,
    StepEvent,
    TaskRequest,
)
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.model.catalog import dollars
from qbot.model.task import ModelUnavailable, TaskModel
from qbot.tasks import events
from qbot.tasks.prompt import system_prompt
from qbot.tasks.runner import AgentRunner, AgentUnavailable

log = logging.getLogger("qbot.tasks")

NO_ANSWER = "qbot's agent stopped without an answer. Ask again."
RESTARTED = "qbot restarted before this Task finished. Ask again."

Status = Literal["working", "done", "failed"]


class TaskModels(Protocol):
    async def for_task(self) -> TaskModel:
        """The model the next Task runs on; `ModelUnavailable` (in words) if it can't run."""
        ...


def budget_stop(budget_usd: float, spent_usd: float) -> str:
    """The line a Task over its budget ends with."""
    return (
        f"qbot stopped this Task at its {dollars(budget_usd)} budget, after spending about "
        f"${spent_usd:.2f}. Raise the Task budget in Settings → Model, or ask for less at once."
    )


class Step(BaseModel):
    at: str
    text: str


class PlanStep(BaseModel):
    text: str
    status: Literal["pending", "in_progress", "completed"]


class TaskCost(BaseModel):
    """What the gateway counted for the Task's model calls: tokens, and on Claude the estimated
    cost in dollars (0 on Ollama, which runs on this Mac)."""

    usd: float
    inputTokens: int
    outputTokens: int
    cacheWriteTokens: int
    cacheReadTokens: int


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
    # What it ran on ("Sonnet 5.5", "qwen3:8b on Ollama"), and what it cost, once it ended.
    model: str | None
    cost: TaskCost | None


def _view(row: Any) -> TaskView:
    return TaskView(
        id=row["id"],
        text=row["text"],
        status=row["status"],
        startedAt=row["started_at"],
        endedAt=row["ended_at"],
        answer=row["answer"],
        failure=row["failure"],
        steps=json.loads(row["steps"]),
        stepCount=row["step_count"],
        plan=json.loads(row["plan"]),
        lines=json.loads(row["lines"]),
        model=row["model"],
        cost=None if row["cost"] is None else TaskCost.model_validate_json(row["cost"]),
    )


def _cost(grant: Grant) -> str | None:
    usage = grant.usage
    if usage.tokens == 0:
        return None
    return TaskCost(
        usd=round(usage.usd, 6),
        inputTokens=usage.input_tokens,
        outputTokens=usage.output_tokens,
        cacheWriteTokens=usage.cache_write_tokens,
        cacheReadTokens=usage.cache_read_tokens,
    ).model_dump_json()


class TaskService:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        gateway: Gateway,
        runner: AgentRunner,
        models: TaskModels,
    ) -> None:
        self._database = database
        self._clock = clock
        self._gateway = gateway
        self._runner = runner
        self._models = models
        self._changed: dict[str, asyncio.Event] = {}
        self._running: set[asyncio.Task[None]] = set()

    def fail_unfinished(self) -> None:
        """At start: a Task the last run of the app left working can't finish now."""
        with self._database.connect() as db:
            db.execute(
                "UPDATE tasks SET status = 'failed', failure = ?, ended_at = ? "
                "WHERE status = 'working'",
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
        job = asyncio.get_running_loop().create_task(self._run(task_id, text))
        self._running.add(job)
        job.add_done_callback(self._running.discard)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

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

    def _end(
        self,
        task_id: str,
        *,
        answer: str | None,
        failure: str | None,
        lines: list[str],
        cost: str | None = None,
    ):
        status = "done" if answer is not None else "failed"
        self._update(
            task_id,
            "status = ?, answer = ?, failure = ?, lines = ?, cost = ?, ended_at = ?",
            (status, answer, failure, json.dumps(lines), cost, timestamp(self._clock())),
        )

    async def _run(self, task_id: str, text: str) -> None:
        """Runs the Task on the model Settings → Model names now, so a change takes effect on
        the next Task."""
        try:
            model = await self._models.for_task()
        except ModelUnavailable as unavailable:
            self._end(task_id, answer=None, failure=str(unavailable), lines=[])
            return
        self._update(task_id, "model = ?", (model.label,))
        grant = self._gateway.open(
            task_id,
            task_id,
            model.choice,
            budget_usd=model.budget_usd,
            ollama_base=model.ollama_base,
        )
        answer: str | None = None
        failure: str | None = None
        steps: list[dict[str, str]] = []
        step_count = 0
        try:
            request = TaskRequest(
                task_id=task_id,
                thread_id=task_id,
                text=text,
                system_prompt=system_prompt(self._clock()),
                model=model.choice,
                key=grant.key,
            )
            async for line in self._runner.run(request):
                event = events.parse_event(line)
                if event is None or answer is not None or failure is not None:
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
        except AgentUnavailable as unavailable:
            failure = str(unavailable)
        except asyncio.CancelledError:
            failure = RESTARTED
            raise
        except Exception:
            log.exception("Task %s: the agent's run failed", task_id)
            failure = NO_ANSWER
        finally:
            self._gateway.close(grant)
            if answer is None and grant.budget_stopped and grant.budget_usd is not None:
                failure = budget_stop(grant.budget_usd, grant.usage.usd)
            if answer is None and failure is None:
                failure = NO_ANSWER
            self._end(
                task_id,
                answer=answer,
                failure=failure,
                lines=list(grant.answer_lines),
                cost=_cost(grant),
            )
