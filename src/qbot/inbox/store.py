"""Proposals in the app's database: opened when a Task's run pauses, decided by the Owner, and
taken (once) by the gateway when the approved call runs.

Everything here reads what the agent reported as untrusted: a paused call counts only if its tool
is marked for approval and its arguments pass the tool's strict input. Otherwise it is refused
before the Owner sees it, and the model is told why when the thread resumes.
"""

import json
import sqlite3
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from qbot.agent.protocol import Decision, PausedEvent
from qbot.deps import Clock, timestamp
from qbot.gateway.tools import (
    NotProposable,
    ToolContext,
    ToolRegistry,
    validation_words,
)
from qbot.tasks.events import one_line

# One Task can't flood the Inbox, whatever it read (software-factory's MAX_PROPOSALS_PER_TASK).
MAX_PROPOSALS_PER_TASK = 5
# A run that pauses more often than this isn't getting anywhere: the Task fails.
MAX_PAUSES_PER_TASK = 10
# What one pause may hold before the app stops reading it as one.
MAX_INTERRUPTS = 5
MAX_ACTIONS = 20
TITLE_LIMIT = 120
# Enough for a proposed Skill's whole SKILL.md (20 KB), which the Inbox shows whole.
DETAIL_LIMIT = 21_000
ID_LIMIT = 200
DECIDED_SHOWN = 50

REJECTED = (
    "The Owner rejected this in the Inbox, so it wasn't done. Don't propose it again unless "
    "the Owner asks."
)
TOO_MANY = (
    f"This Task has already proposed {MAX_PROPOSALS_PER_TASK} things, the most one Task may. "
    "Answer with what you have."
)
NO_SUCH_PROPOSAL = "There's no such Proposal."

Status = Literal["waiting", "approved", "rejected"]


class ProposalView(BaseModel):
    id: str
    kind: str
    kindLabel: str
    # The Approve button's word for this kind ("Remember" for a Fact).
    approveLabel: str
    title: str
    detail: str
    status: Status
    createdAt: str
    decidedAt: str | None
    taskId: str
    taskText: str
    # The Conversation of its Task (qbot#7), for the link to it; None for a Task from before.
    conversationId: str | None


class AlreadyDecided(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(f"That Proposal was already {status}.")


class MalformedPause(Exception):
    """The agent's pause can't be followed (too large, or too many for one Task)."""


def _no_tool(name: str) -> str:
    return f"qbot has no tool named {one_line(name, 64)} that waits for approval."


def _detail(text: str) -> str:
    text = text.replace("\x00", "").strip()
    return text if len(text) <= DETAIL_LIMIT else text[: DETAIL_LIMIT - 1] + "…"


def open_pause(
    db: sqlite3.Connection,
    *,
    task_id: str,
    thread_id: str,
    paused: PausedEvent,
    tools: ToolRegistry,
    clock: Clock,
) -> int:
    """Records a paused run's calls: a waiting Proposal for each one the Owner can decide, a
    refusal for the rest. Returns how many wait for the Owner (0: resume at once)."""
    if (
        not paused.interrupts
        or len(paused.interrupts) > MAX_INTERRUPTS
        or any(not i.actions or len(i.actions) > MAX_ACTIONS for i in paused.interrupts)
        or any(not 1 <= len(i.id) <= ID_LIMIT for i in paused.interrupts)
    ):
        raise MalformedPause("qbot's agent paused in a way qbot can't follow.")
    (pauses,) = db.execute(
        "SELECT COUNT(DISTINCT pause_id) FROM proposals WHERE task_id = ?", (task_id,)
    ).fetchone()
    if pauses >= MAX_PAUSES_PER_TASK:
        raise MalformedPause(f"qbot paused this Task more than {MAX_PAUSES_PER_TASK} times.")
    (proposed,) = db.execute(
        "SELECT COUNT(*) FROM proposals WHERE task_id = ? AND status != 'refused'", (task_id,)
    ).fetchone()
    context = ToolContext(
        task_id=task_id, thread_id=thread_id, db=db, clock=clock, add_answer_line=lambda _: None
    )
    now = timestamp(clock())
    pause_id = uuid.uuid4().hex
    waiting = 0
    for interrupt in paused.interrupts:
        for position, action in enumerate(interrupt.actions):
            row: dict[str, Any] = {
                "tool": one_line(action.tool, 64),
                "kind": "",
                "kind_label": "",
                "approve_label": "Approve",
                "title": "",
                "detail": "",
                "arguments": "{}",
                "status": "refused",
                "refusal": None,
            }
            tool = tools.get(action.tool)
            try:
                if tool is None or tool.proposal is None:
                    raise NotProposable(_no_tool(action.tool))
                try:
                    arguments = tool.input.model_validate_json(json.dumps(action.arguments))
                except ValidationError as error:
                    raise NotProposable(validation_words(error)) from None
                if proposed >= MAX_PROPOSALS_PER_TASK:
                    raise NotProposable(TOO_MANY)
                text = tool.proposal.describe(context, arguments)
                row |= {
                    "kind": tool.proposal.id,
                    "kind_label": tool.proposal.label,
                    "approve_label": tool.proposal.approve,
                    "title": one_line(text.title, TITLE_LIMIT) or tool.proposal.label,
                    "detail": _detail(text.detail),
                    "arguments": arguments.model_dump_json(),
                    "status": "waiting",
                }
                proposed += 1
                waiting += 1
            except NotProposable as refused:
                row["refusal"] = one_line(refused.reason, 300)
            db.execute(
                "INSERT INTO proposals (id, task_id, thread_id, pause_id, interrupt_id, position, "
                "tool, kind, kind_label, approve_label, title, detail, arguments, status, refusal, "
                "created_at) VALUES (:id, :task_id, :thread_id, :pause_id, :interrupt_id, "
                ":position, :tool, :kind, :kind_label, :approve_label, :title, :detail, "
                ":arguments, :status, :refusal, :created_at)",
                row
                | {
                    "id": uuid.uuid4().hex,
                    "task_id": task_id,
                    "thread_id": thread_id,
                    "pause_id": pause_id,
                    "interrupt_id": interrupt.id,
                    "position": position,
                    "created_at": now,
                },
            )
    return waiting


def decisions(db: sqlite3.Connection, task_id: str) -> dict[str, list[Decision]] | None:
    """The decisions to resume the Task's latest pause with, or None while any call waits."""
    latest = db.execute(
        "SELECT pause_id FROM proposals WHERE task_id = ? ORDER BY created_at DESC, rowid DESC "
        "LIMIT 1",
        (task_id,),
    ).fetchone()
    if latest is None:
        return None
    rows = db.execute(
        "SELECT interrupt_id, status, refusal FROM proposals WHERE pause_id = ? ORDER BY rowid",
        (latest["pause_id"],),
    ).fetchall()
    if any(row["status"] == "waiting" for row in rows):
        return None
    resume: dict[str, list[Decision]] = {}
    for row in rows:
        match row["status"]:
            case "approved":
                decision = Decision(type="approve")
            case "rejected":
                decision = Decision(type="reject", message=REJECTED)
            case _:
                decision = Decision(type="reject", message=row["refusal"] or REJECTED)
        resume.setdefault(row["interrupt_id"], []).append(decision)
    return resume


_VIEW = (
    "SELECT p.*, t.text AS task_text, c.conversation_id FROM proposals p "
    "JOIN tasks t ON t.id = p.task_id LEFT JOIN conversation_tasks c ON c.task_id = p.task_id "
)


def _view(row: sqlite3.Row) -> ProposalView:
    return ProposalView(
        id=row["id"],
        kind=row["kind"],
        kindLabel=row["kind_label"],
        approveLabel=row["approve_label"],
        title=row["title"],
        detail=row["detail"],
        status=row["status"],
        createdAt=row["created_at"],
        decidedAt=row["decided_at"],
        taskId=row["task_id"],
        taskText=row["task_text"],
        conversationId=row["conversation_id"],
    )


def get(db: sqlite3.Connection, proposal_id: str) -> ProposalView | None:
    row = db.execute(_VIEW + "WHERE p.id = ? AND p.status != 'refused'", (proposal_id,)).fetchone()
    return None if row is None else _view(row)


def listing(db: sqlite3.Connection) -> list[ProposalView]:
    """The Inbox: waiting Proposals, oldest first, then the latest decided ones, newest first."""
    waiting = db.execute(
        _VIEW + "WHERE p.status = 'waiting' ORDER BY p.created_at, p.rowid"
    ).fetchall()
    decided = db.execute(
        _VIEW + "WHERE p.status IN ('approved', 'rejected') "
        "ORDER BY p.decided_at DESC, p.rowid DESC LIMIT ?",
        (DECIDED_SHOWN,),
    ).fetchall()
    return [_view(row) for row in [*waiting, *decided]]


def decide(db: sqlite3.Connection, proposal_id: str, *, approve: bool, now: str) -> ProposalView:
    """Approves or rejects a waiting Proposal. LookupError if there's none; AlreadyDecided if
    it was decided before (here, or on another Surface)."""
    found = get(db, proposal_id)
    if found is None:
        raise LookupError(proposal_id)
    status = "approved" if approve else "rejected"
    changed = db.execute(
        "UPDATE proposals SET status = ?, decided_at = ? WHERE id = ? AND status = 'waiting'",
        (status, now, proposal_id),
    ).rowcount
    if changed == 0:
        current = get(db, proposal_id)
        raise AlreadyDecided(current.status if current is not None else status)
    view = get(db, proposal_id)
    if view is None:
        raise LookupError(proposal_id)
    return view


def take_approval(
    db: sqlite3.Connection, *, thread_id: str, tool: str, arguments: str, now: str
) -> bool:
    """For the gateway, as an approved call is about to run: marks one approved, not yet run
    Proposal of this thread for exactly this call as run. False if there's none."""
    row = db.execute(
        "SELECT id FROM proposals WHERE thread_id = ? AND tool = ? AND arguments = ? "
        "AND status = 'approved' AND ran_at IS NULL ORDER BY rowid LIMIT 1",
        (thread_id, tool, arguments),
    ).fetchone()
    if row is None:
        return False
    db.execute("UPDATE proposals SET ran_at = ? WHERE id = ?", (now, row["id"]))
    return True
