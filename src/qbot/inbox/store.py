"""Proposals in the app's database: opened when a Task's run pauses, decided by the Owner, and
taken (once) by the gateway when the approved call runs.

**App-made Proposals** (`app_proposals`): what the app itself opens from the Owner's chat words,
with no Task behind it (a Watch, qbot#19). To add a kind, write `src/qbot/<area>/inbox_kinds.py`
exporting `kinds = [AppProposalKind(id=, label=, decided=)]`, and open one with
`open_app_proposal`. The Inbox lists them beside the agent's; Approve or Reject calls the kind's
`decided(db, ref, approved, now)` in the same transaction as the decision. Their view has no
`taskId` (nothing to resume) and a `see` link to the page that shows what it is about.

Everything here reads what the agent reported as untrusted: a paused call counts only if its tool
is marked for approval and its arguments pass the tool's strict input. Otherwise it is refused
before the Owner sees it, and the model is told why when the thread resumes.
"""

import importlib
import json
import pkgutil
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib.util import find_spec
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


class SeeAlso(BaseModel):
    label: str
    path: str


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
    # The Task that proposed it; None for one the app made from the Owner's words (a Watch).
    taskId: str | None
    taskText: str | None
    # The Conversation of its Task (qbot#7), for the link to it; None for a Task from before.
    conversationId: str | None
    # An app-made one's page ("See watch #1 on the Watches page").
    see: SeeAlso | None = None


@dataclass(frozen=True)
class AppProposalKind:
    """A kind of Proposal the app opens itself (see the module's docstring)."""

    id: str
    label: str
    decided: Callable[[sqlite3.Connection, str, bool, str], None]
    """`(db, ref, approved, now)`: the Owner's decision, in the decision's transaction."""
    approve: str = "Approve"


@cache
def _app_kinds() -> dict[str, AppProposalKind]:
    import qbot

    found: dict[str, AppProposalKind] = {}
    for module in sorted(pkgutil.iter_modules(qbot.__path__), key=lambda m: m.name):
        name = f"qbot.{module.name}.inbox_kinds"
        if module.ispkg and find_spec(name) is not None:
            for kind in importlib.import_module(name).kinds:
                found[kind.id] = kind
    return found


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


def _app_view(row: sqlite3.Row) -> ProposalView:
    see = None
    if row["see_path"] is not None:
        see = SeeAlso(label=row["see_label"] or row["see_path"], path=row["see_path"])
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
        taskId=None,
        taskText=None,
        conversationId=None,
        see=see,
    )


def _get_app(db: sqlite3.Connection, proposal_id: str) -> ProposalView | None:
    row = db.execute(
        "SELECT * FROM app_proposals WHERE id = ? AND status != 'withdrawn'", (proposal_id,)
    ).fetchone()
    return None if row is None else _app_view(row)


def get(db: sqlite3.Connection, proposal_id: str) -> ProposalView | None:
    row = db.execute(_VIEW + "WHERE p.id = ? AND p.status != 'refused'", (proposal_id,)).fetchone()
    return _get_app(db, proposal_id) if row is None else _view(row)


def listing(db: sqlite3.Connection) -> list[ProposalView]:
    """The Inbox: waiting Proposals, oldest first, then the latest decided ones, newest first."""
    waiting = [
        _view(row)
        for row in db.execute(
            _VIEW + "WHERE p.status = 'waiting' ORDER BY p.created_at, p.rowid"
        ).fetchall()
    ] + [
        _app_view(row)
        for row in db.execute(
            "SELECT * FROM app_proposals WHERE status = 'waiting' ORDER BY created_at, rowid"
        ).fetchall()
    ]
    decided = [
        _view(row)
        for row in db.execute(
            _VIEW + "WHERE p.status IN ('approved', 'rejected') "
            "ORDER BY p.decided_at DESC, p.rowid DESC LIMIT ?",
            (DECIDED_SHOWN,),
        ).fetchall()
    ] + [
        _app_view(row)
        for row in db.execute(
            "SELECT * FROM app_proposals WHERE status IN ('approved', 'rejected') "
            "ORDER BY decided_at DESC, rowid DESC LIMIT ?",
            (DECIDED_SHOWN,),
        ).fetchall()
    ]
    waiting.sort(key=lambda p: p.createdAt)
    decided.sort(key=lambda p: p.decidedAt or "", reverse=True)
    return [*waiting, *decided[:DECIDED_SHOWN]]


def open_app_proposal(
    db: sqlite3.Connection,
    kind: AppProposalKind,
    *,
    ref: str,
    title: str,
    detail: str,
    see: SeeAlso | None,
    now: str,
) -> str:
    """Opens an app-made Proposal of `kind` about the area's `ref`; returns its id."""
    proposal_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO app_proposals (id, kind, kind_label, approve_label, ref, title, detail, "
        "see_path, see_label, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)",
        (
            proposal_id,
            kind.id,
            kind.label,
            kind.approve,
            ref,
            one_line(title, TITLE_LIMIT) or kind.label,
            _detail(detail),
            None if see is None else see.path,
            None if see is None else see.label,
            now,
        ),
    )
    return proposal_id


def waiting_app_proposal(db: sqlite3.Connection, kind_id: str, ref: str) -> str | None:
    """The id of the app-made Proposal of `kind_id` about `ref` that waits, if one does."""
    row = db.execute(
        "SELECT id FROM app_proposals WHERE kind = ? AND ref = ? AND status = 'waiting'",
        (kind_id, ref),
    ).fetchone()
    return None if row is None else row["id"]


def withdraw_app_proposals(db: sqlite3.Connection, kind_id: str, ref: str, now: str) -> None:
    """What `ref` was is gone: its waiting Proposal leaves the Inbox, undecided."""
    db.execute(
        "UPDATE app_proposals SET status = 'withdrawn', decided_at = ? "
        "WHERE kind = ? AND ref = ? AND status = 'waiting'",
        (now, kind_id, ref),
    )


def _decide_app(db: sqlite3.Connection, proposal_id: str, *, approve: bool, now: str) -> None:
    row = db.execute("SELECT * FROM app_proposals WHERE id = ?", (proposal_id,)).fetchone()
    if row is None:
        raise LookupError(proposal_id)
    status = "approved" if approve else "rejected"
    changed = db.execute(
        "UPDATE app_proposals SET status = ?, decided_at = ? WHERE id = ? AND status = 'waiting'",
        (status, now, proposal_id),
    ).rowcount
    if changed == 0:
        raise AlreadyDecided(row["status"])
    kind = _app_kinds().get(row["kind"])
    if kind is None:
        raise LookupError(proposal_id)
    kind.decided(db, row["ref"], approve, now)


def decide(db: sqlite3.Connection, proposal_id: str, *, approve: bool, now: str) -> ProposalView:
    """Approves or rejects a waiting Proposal. LookupError if there's none; AlreadyDecided if
    it was decided before (here, or on another Surface)."""
    found = get(db, proposal_id)
    if found is None:
        raise LookupError(proposal_id)
    if found.taskId is None:
        _decide_app(db, proposal_id, approve=approve, now=now)
        view = get(db, proposal_id)
        if view is None:
            raise LookupError(proposal_id)
        return view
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
    db: sqlite3.Connection, *, task_id: str, thread_id: str, tool: str, arguments: str, now: str
) -> str | None:
    """For the gateway, as an approved call is about to run: marks one approved, not yet run
    Proposal of this Task (on its thread) for exactly this call as run, and gives its id. None
    if there's none: a later Task of the Conversation never runs an earlier one's approval."""
    row = db.execute(
        "SELECT id FROM proposals WHERE task_id = ? AND thread_id = ? AND tool = ? "
        "AND arguments = ? AND status = 'approved' AND ran_at IS NULL ORDER BY rowid LIMIT 1",
        (task_id, thread_id, tool, arguments),
    ).fetchone()
    if row is None:
        return None
    db.execute("UPDATE proposals SET ran_at = ? WHERE id = ?", (now, row["id"]))
    return row["id"]


def give_back_approval(db: sqlite3.Connection, proposal_id: str) -> None:
    """For the gateway, when an approved call that was taken failed: it may run again."""
    db.execute("UPDATE proposals SET ran_at = NULL WHERE id = ?", (proposal_id,))
