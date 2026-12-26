"""Proposals in the app's database: opened when a Task's run pauses, decided by the Owner, and
taken (once) by the gateway when the approved call runs.

**App-made Proposals** (`app_proposals`): what the app itself opens from the Owner's chat words,
with no Task behind it (a Watch, qbot#19; a Schedule, qbot#153). To add a kind, write
`src/qbot/<area>/inbox_kinds.py` exporting `kinds = [AppProposalKind(id=, label=, decided=)]`, and
open one with `open_app_proposal`. The Inbox lists them beside the agent's; Approve or Reject calls
the kind's `decided(db, ref, approved, now)` in the same transaction as the decision; it raises
`DecisionRefused` when that can't be done now, and the Proposal goes on waiting. Their view has no
`taskId` (nothing to resume) and a `see` link to the page that shows what it is about.

**An editable Proposal** (qbot#55): a kind with `editable=` and `second=`
(`qbot.gateway.tools.Editable`) keeps the agent's `arguments` as they were proposed, so the gateway
still matches the call the agent makes, and keeps the Owner's decision beside them: which approve
button (`choice`) and the text the Owner left in the field (`owner_text`), checked by the tool's
strict input when they decide. The gateway runs the call with the Owner's text
(`take_approval`); `approved` reads the decision back. Each Proposal has a page of its own in the
web Inbox, `inbox_path(id)`.

**A Question** (qbot#116): a kind with `answer_max=` waits for the Owner's words. Answering it is
approving it with `text` (kept in `owner_text`), skipping it is rejecting it, and `question` in its
view holds the suggested answers and the answer. One with `choices_only=` (what an MCP server asks
to confirm, qbot#121) takes only one of its choices, and no message in the chat answers it. It
doesn't count towards `MAX_PROPOSALS_PER_TASK`: the Owner already approved its call, or let it run.

**Always allow** (ADR-0004 amendment): a kind with `may_always=` (a connection's read) may be
approved so that its tool goes On (`always`). Every Task under way still pauses before that tool, as
it was told to when its run began, so `open_pause` lets such a call through as the app's own
decision (`decided_by` 'app', shown nowhere). That is no approval of the Owner's: the gateway
holds the call to the rules of any On tool.

Everything here reads what the agent reported as untrusted: a paused call counts only if its tool
is marked for approval and its arguments pass the tool's strict input. Otherwise it is refused
before the Owner sees it, and the model is told why when the thread resumes; a call to a tool that
needs no approval goes on to the gateway, which decides as for any call.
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
from starlette.datastructures import State

from qbot.agent.protocol import Decision, PausedEvent
from qbot.deps import Clock, timestamp
from qbot.gateway.tools import (
    Approved,
    Choice,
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
# Pauses in all, with those only for tools the Owner has since set On, which nobody waits for.
MAX_PAUSES_IN_ALL = 40
# What one pause may hold before the app stops reading it as one.
MAX_INTERRUPTS = 5
MAX_ACTIONS = 20
TITLE_LIMIT = 120
# Enough for a proposed Skill's whole SKILL.md (20 KB), which the Inbox shows whole.
DETAIL_LIMIT = 21_000
ID_LIMIT = 200
# The app's own words to the model for a call it refused: room for a parser's expected forms.
REFUSAL_LIMIT = 1000
DECIDED_SHOWN = 50

REJECTED = (
    "The Owner rejected this in the Inbox, so it wasn't done. Don't propose it again unless "
    "the Owner asks."
)
SKIPPED = (
    "The Owner skipped this question. Carry on with what you have, go with the most sensible "
    "assumption, and say in your answer what you assumed. Don't ask it again."
)
TOO_MANY = (
    f"This Task has already proposed {MAX_PROPOSALS_PER_TASK} things, the most one Task may. "
    "Answer with what you have."
)
NO_SUCH_PROPOSAL = "There's no such Proposal."
NO_SUCH_BUTTON = "This Proposal has no such button."
NOTHING_TO_EDIT = "This Proposal has nothing to edit."
NO_ANSWER = "Write an answer, or choose Skip."
PICK_ONE = "Choose one of its buttons. Nothing was done."
TOOL_GONE = "qbot no longer has the tool this Proposal is for, so it can't run as you edited it."

Status = Literal["waiting", "approved", "rejected"]


class SeeAlso(BaseModel):
    label: str
    path: str


class EditView(BaseModel):
    """A Proposal's editable field (`qbot.gateway.tools.Editable`): the web Inbox's text box."""

    label: str
    # What the agent wrote: the text box starts with it.
    agentText: str
    # The field's cap, from the tool's strict input.
    maxLength: int
    # What the Owner left there when they approved (what ran); None until then.
    ownerText: str | None


class QuestionView(BaseModel):
    """What a Question waits for (`qbot.gateway.tools.ProposalKind.answer_max`)."""

    # Answers the agent suggested, to tap; the Owner may always write their own.
    choices: list[str]
    maxLength: int
    # The Owner's answer; None until then, or when they skipped it.
    answer: str | None
    # Only one of `choices` answers it, and it is rejected rather than skipped.
    choicesOnly: bool = False


class ProposalView(BaseModel):
    id: str
    kind: str
    kindLabel: str
    # The Approve button's word for this kind ("Remember" for a Fact).
    approveLabel: str
    # A second approve button's word ("Save as draft"), for a kind that has one.
    secondLabel: str | None = None
    # Which approve button the Owner pressed, once approved.
    choice: Choice | None = None
    # Whether "Always allow" may be offered, and whether the Owner chose it.
    mayAlways: bool = False
    always: bool = False
    edit: EditView | None = None
    # Set for a Question: the Owner answers it rather than approves it.
    question: QuestionView | None = None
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

    def outcome(self) -> str:
        """How it was decided, for a chat: "Approved", "Rejected", or for a kind with a second
        button the one pressed, "Approved (Save as draft)"; or "Always allowed". A Question
        is "Answered" or "Skipped"."""
        if self.question is not None:
            no = "Rejected" if self.question.choicesOnly else "Skipped"
            return {"approved": "Answered", "rejected": no}.get(self.status, "")
        if self.status == "rejected":
            return "Rejected"
        if self.status != "approved":
            return ""
        if self.always:
            return "Always allowed"
        if self.secondLabel is None:
            return "Approved"
        pressed = self.secondLabel if self.choice == "second" else self.approveLabel
        return f"Approved ({pressed})"

    def edit_text(self) -> str | None:
        """The editable field's text as a chat shows it: what ran, once approved; else what the
        agent wrote."""
        if self.edit is None:
            return None
        return self.edit.ownerText if self.edit.ownerText is not None else self.edit.agentText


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
    def __init__(self, status: str, *, question: bool = False) -> None:
        if question:
            done = "skipped" if status == "rejected" else "answered"
            super().__init__(f"That question was already {done}.")
        else:
            super().__init__(f"That Proposal was already {status}.")


class MalformedPause(Exception):
    """The agent's pause can't be followed (too large, or too many for one Task)."""


class DecisionRefused(Exception):
    """The decision can't be taken as asked (a button the Proposal hasn't, or the Owner's text
    doesn't fit the tool's input): nothing was decided, and nothing runs."""


def inbox_path(proposal_id: str) -> str:
    """The web Inbox's page for one Proposal (prefix `Settings.origin` for a link from a chat)."""
    return f"/inbox/{proposal_id}"


def _no_tool(name: str) -> str:
    return f"qbot has no tool named {one_line(name, 64)} that waits for approval."


def _detail(text: str) -> str:
    text = text.replace("\x00", "").strip()
    return text if len(text) <= DETAIL_LIMIT else text[: DETAIL_LIMIT - 1] + "…"


def paused_tools(db: sqlite3.Connection, task_id: str) -> set[str]:
    """The tools the Task's latest pause was for. A run that resumes it must pause before the
    same ones again, whatever their switches say since: the agent matches the decisions to the
    calls it paused before, and a call the Owner rejected must not run."""
    rows = db.execute(
        "SELECT tool FROM proposals WHERE pause_id = (SELECT pause_id FROM proposals "
        "WHERE task_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1)",
        (task_id,),
    ).fetchall()
    return {row["tool"] for row in rows}


def _insert(
    db: sqlite3.Connection,
    row: dict[str, Any],
    task_id: str,
    thread_id: str,
    pause_id: str,
    interrupt_id: str,
    position: int,
    now: str,
) -> None:
    db.execute(
        "INSERT INTO proposals (id, task_id, thread_id, pause_id, interrupt_id, position, "
        "tool, kind, kind_label, approve_label, second_label, edit_field, edit_label, "
        "edit_max, answer_max, choices, choices_only, may_always, title, detail, arguments, "
        "status, refusal, created_at, decided_at, decided_by) VALUES (:id, "
        ":task_id, :thread_id, :pause_id, :interrupt_id, :position, :tool, :kind, "
        ":kind_label, :approve_label, :second_label, :edit_field, :edit_label, :edit_max, "
        ":answer_max, :choices, :choices_only, :may_always, :title, :detail, :arguments, "
        ":status, :refusal, :created_at, :decided_at, :decided_by)",
        row
        | {
            "id": uuid.uuid4().hex,
            "task_id": task_id,
            "thread_id": thread_id,
            "pause_id": pause_id,
            "interrupt_id": interrupt_id,
            "position": position,
            "created_at": now,
        },
    )


def open_pause(
    db: sqlite3.Connection,
    *,
    task_id: str,
    thread_id: str,
    paused: PausedEvent,
    tools: ToolRegistry,
    clock: Clock,
    state: State | None = None,
) -> int:
    """Records a paused run's calls: a waiting Proposal for each one the Owner can decide, a
    refusal for the rest. Returns how many wait for the Owner (0: resume at once). `describe`
    gets the app's `state` (`ToolContext.state`), to ask an area's service whether the call
    could run (a Reply asks whether Gmail is connected)."""
    if (
        not paused.interrupts
        or len(paused.interrupts) > MAX_INTERRUPTS
        or any(not i.actions or len(i.actions) > MAX_ACTIONS for i in paused.interrupts)
        or any(not 1 <= len(i.id) <= ID_LIMIT for i in paused.interrupts)
    ):
        raise MalformedPause("qbot's agent paused in a way qbot can't follow.")
    (pauses, in_all) = db.execute(
        "SELECT COUNT(DISTINCT IIF(decided_by IS 'app', NULL, pause_id)), "
        "COUNT(DISTINCT pause_id) FROM proposals WHERE task_id = ?",
        (task_id,),
    ).fetchone()
    if pauses >= MAX_PAUSES_PER_TASK or in_all >= MAX_PAUSES_IN_ALL:
        raise MalformedPause(f"qbot paused this Task more than {MAX_PAUSES_PER_TASK} times.")
    (proposed,) = db.execute(
        "SELECT COUNT(*) FROM proposals WHERE task_id = ? AND status != 'refused' "
        "AND NOT choices_only AND decided_by IS NOT 'app'",
        (task_id,),
    ).fetchone()
    context = ToolContext(
        task_id=task_id,
        thread_id=thread_id,
        db=db,
        clock=clock,
        add_answer_line=lambda _: None,
        state=state if state is not None else State(),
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
                "second_label": None,
                "edit_field": None,
                "edit_label": None,
                "edit_max": None,
                "answer_max": None,
                "choices": None,
                "choices_only": False,
                "may_always": False,
                "decided_at": None,
                "decided_by": None,
                "title": "",
                "detail": "",
                "arguments": "{}",
                "status": "refused",
                "refusal": None,
            }
            tool = tools.get(action.tool)
            if tool is not None and tool.proposal is None:
                # On since this run began (allowed here, or in another Task): the call goes
                # through, held to an On tool's rules.
                row |= {"status": "approved", "decided_at": now, "decided_by": "app"}
                _insert(db, row, task_id, thread_id, pause_id, interrupt.id, position, now)
                continue
            try:
                if tool is None or tool.proposal is None:
                    raise NotProposable(_no_tool(action.tool))
                try:
                    arguments = tool.input.model_validate_json(json.dumps(action.arguments))
                except ValidationError as error:
                    raise NotProposable(validation_words(error)) from None
                counted = not tool.proposal.choices_only
                if counted and proposed >= MAX_PROPOSALS_PER_TASK:
                    raise NotProposable(TOO_MANY)
                text = tool.proposal.describe(context, arguments)
                editable = tool.proposal.editable
                row |= {
                    "kind": tool.proposal.id,
                    "kind_label": tool.proposal.label,
                    "approve_label": tool.proposal.approve,
                    "second_label": tool.proposal.second,
                    "edit_field": None if editable is None else editable.field,
                    "edit_label": None if editable is None else editable.label,
                    "edit_max": None if editable is None else tool.edit_cap(editable.field),
                    "answer_max": tool.proposal.answer_max,
                    "choices": json.dumps(text.choices, ensure_ascii=False)
                    if tool.proposal.answer_max is not None
                    else None,
                    "choices_only": tool.proposal.choices_only,
                    "may_always": tool.proposal.may_always,
                    "title": one_line(text.title, TITLE_LIMIT) or tool.proposal.label,
                    "detail": _detail(text.detail),
                    "arguments": arguments.model_dump_json(),
                    "status": "waiting",
                }
                proposed += counted
                waiting += 1
            except NotProposable as refused:
                row["refusal"] = one_line(refused.reason, REFUSAL_LIMIT)
            _insert(db, row, task_id, thread_id, pause_id, interrupt.id, position, now)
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
        "SELECT interrupt_id, status, refusal, answer_max, choices_only FROM proposals "
        "WHERE pause_id = ? ORDER BY rowid",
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
                asked = row["answer_max"] is not None and not row["choices_only"]
                words = SKIPPED if asked else REJECTED
                decision = Decision(type="reject", message=words)
            case _:
                decision = Decision(type="reject", message=row["refusal"] or REJECTED)
        resume.setdefault(row["interrupt_id"], []).append(decision)
    return resume


_VIEW = (
    "SELECT p.*, t.text AS task_text, c.conversation_id FROM proposals p "
    "JOIN tasks t ON t.id = p.task_id LEFT JOIN conversation_tasks c ON c.task_id = p.task_id "
)


def _agent_text(row: sqlite3.Row) -> str:
    """What the agent wrote in the Proposal's editable field."""
    value = json.loads(row["arguments"]).get(row["edit_field"])
    return value if isinstance(value, str) else ""


def _edit_view(row: sqlite3.Row) -> EditView | None:
    if row["edit_field"] is None:
        return None
    return EditView(
        label=row["edit_label"] or row["edit_field"],
        agentText=_agent_text(row),
        maxLength=row["edit_max"] or 0,
        ownerText=row["owner_text"],
    )


def _question_view(row: sqlite3.Row) -> QuestionView | None:
    if row["answer_max"] is None:
        return None
    return QuestionView(
        choices=json.loads(row["choices"] or "[]"),
        maxLength=row["answer_max"],
        answer=row["owner_text"],
        choicesOnly=bool(row["choices_only"]),
    )


def _view(row: sqlite3.Row) -> ProposalView:
    return ProposalView(
        id=row["id"],
        kind=row["kind"],
        kindLabel=row["kind_label"],
        approveLabel=row["approve_label"],
        secondLabel=row["second_label"],
        choice=row["choice"],
        mayAlways=bool(row["may_always"]),
        always=bool(row["always"]),
        edit=_edit_view(row),
        question=_question_view(row),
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


def waiting_question(db: sqlite3.Connection, task_id: str) -> ProposalView | None:
    """The Question the Task waits on, the oldest if there are several."""
    row = db.execute(
        _VIEW + "WHERE p.task_id = ? AND p.status = 'waiting' AND p.answer_max IS NOT NULL "
        "ORDER BY p.rowid LIMIT 1",
        (task_id,),
    ).fetchone()
    return None if row is None else _view(row)


def waiting_questions(db: sqlite3.Connection, conversation_id: str) -> list[str]:
    """The ids of the Questions waiting in a Conversation that a message may answer, oldest
    first."""
    rows = db.execute(
        "SELECT p.id FROM proposals p JOIN conversation_tasks c ON c.task_id = p.task_id "
        "WHERE c.conversation_id = ? AND p.status = 'waiting' AND p.answer_max IS NOT NULL "
        "AND NOT p.choices_only "
        "ORDER BY p.rowid",
        (conversation_id,),
    ).fetchall()
    return [row["id"] for row in rows]


def always_call(db: sqlite3.Connection, proposal_id: str) -> tuple[str, str]:
    """The tool a waiting Proposal calls and what the call is bound to (`qbot.mcp.tools`), for
    "Always allow". LookupError, AlreadyDecided or DecisionRefused as `decide` raises them."""
    view = get(db, proposal_id)
    if view is None:
        raise LookupError(proposal_id)
    if view.status != "waiting":
        raise AlreadyDecided(view.status)
    if not view.mayAlways:
        raise DecisionRefused(NO_SUCH_BUTTON)
    row = db.execute(
        "SELECT tool, arguments FROM proposals WHERE id = ?", (proposal_id,)
    ).fetchone()
    return row["tool"], str(json.loads(row["arguments"]).get("binding", ""))


def suggested(db: sqlite3.Connection, proposal_id: str, place: int) -> str | None:
    """The answer at `place` among those a Question suggested: what its button says."""
    view = get(db, proposal_id)
    if view is None or view.question is None or not 0 <= place < len(view.question.choices):
        return None
    return view.question.choices[place]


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
            _VIEW + "WHERE p.status IN ('approved', 'rejected') AND p.kind != '' "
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
    thread: str | None = None,
) -> str:
    """Opens an app-made Proposal of `kind` about the area's `ref`; returns its id. `thread` is
    where it is shown besides the Inbox (`ChatCommandContext.private_thread`)."""
    proposal_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO app_proposals (id, kind, kind_label, approve_label, ref, title, detail, "
        "see_path, see_label, status, created_at, thread) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?)",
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
            thread,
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
    if row["status"] != "waiting":
        raise AlreadyDecided(row["status"])
    kind = _app_kinds().get(row["kind"])
    if kind is None:
        raise LookupError(proposal_id)
    # First, since it may refuse: then nothing is decided. The transaction holds the write lock.
    kind.decided(db, row["ref"], approve, now)
    db.execute(
        "UPDATE app_proposals SET status = ?, decided_at = ? WHERE id = ?",
        ("approved" if approve else "rejected", now, proposal_id),
    )


def _edit_words(label: str, text: str, error: ValidationError) -> str:
    """Why the Owner's text doesn't fit, in their words, never repeating it."""
    for problem in error.errors(include_input=False, include_url=False):
        context = problem.get("ctx") or {}
        if problem["type"] == "string_too_long":
            return (
                f"{label} is too long: {len(text):,} characters, and the most it may be is "
                f"{context.get('max_length', 0):,}. Nothing was done: shorten it and try again."
            )
        if problem["type"] == "string_too_short":
            return f"{label} can't be empty. Nothing was done."
    return f"{label} doesn't fit: {validation_words(error)} Nothing was done."


def _answer(row: sqlite3.Row, text: str | None) -> str:
    """The Owner's answer to a Question, once it fits."""
    answer = (text or "").replace("\x00", "").strip()
    if row["choices_only"] and answer not in json.loads(row["choices"] or "[]"):
        raise DecisionRefused(PICK_ONE)
    if not answer:
        raise DecisionRefused(NO_ANSWER)
    if len(answer) > row["answer_max"]:
        raise DecisionRefused(
            f"Your answer is too long: {len(answer):,} characters, and the most it may be is "
            f"{row['answer_max']:,}. Nothing was done: shorten it and try again."
        )
    return answer


def _owner_text(row: sqlite3.Row, text: str | None, tools: ToolRegistry | None) -> str | None:
    """The text the call will run with: the Owner's, once the tool's strict input takes it; for
    a Question, their answer."""
    if row["answer_max"] is not None:
        return _answer(row, text)
    if row["edit_field"] is None:
        if text is not None:
            raise DecisionRefused(NOTHING_TO_EDIT)
        return None
    if text is None or text == _agent_text(row):
        return _agent_text(row)
    tool = None if tools is None else tools.get(row["tool"])
    if tool is None:
        raise DecisionRefused(TOOL_GONE)
    arguments = json.loads(row["arguments"]) | {row["edit_field"]: text}
    try:
        tool.input.model_validate_json(json.dumps(arguments))
    except ValidationError as error:
        raise DecisionRefused(
            _edit_words(row["edit_label"] or row["edit_field"], text, error)
        ) from None
    return text


def decide(
    db: sqlite3.Connection,
    proposal_id: str,
    *,
    approve: bool,
    now: str,
    choice: Choice = "approve",
    text: str | None = None,
    tools: ToolRegistry | None = None,
    always: bool = False,
) -> ProposalView:
    """Approves or rejects a waiting Proposal. To approve, `choice` is the button pressed (the
    kind's second one is "second"), and `text` the Owner's text for its editable field (None: as
    the agent wrote it), checked against the tool's input in `tools`; for a Question, their answer
    (rejecting one skips it). `always`: they approved it with
    "Always allow" (the tool is On already: `qbot.surfaces.actions`). LookupError if there's no
    such Proposal; AlreadyDecided if it was decided before (here, or on another Surface);
    DecisionRefused if it can't be approved that way (nothing is decided)."""
    found = get(db, proposal_id)
    if found is None:
        raise LookupError(proposal_id)
    if found.taskId is None:
        if approve and (choice != "approve" or text is not None):
            raise DecisionRefused(NO_SUCH_BUTTON if choice != "approve" else NOTHING_TO_EDIT)
        _decide_app(db, proposal_id, approve=approve, now=now)
        view = get(db, proposal_id)
        if view is None:
            raise LookupError(proposal_id)
        return view
    row = db.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    question = found.question is not None and not found.question.choicesOnly
    if found.status != "waiting":
        raise AlreadyDecided(found.status, question=question)
    owner_text: str | None = None
    if approve:
        if choice == "second" and row["second_label"] is None:
            raise DecisionRefused(NO_SUCH_BUTTON)
        owner_text = _owner_text(row, text, tools)
    status = "approved" if approve else "rejected"
    changed = db.execute(
        "UPDATE proposals SET status = ?, decided_at = ?, choice = ?, owner_text = ?, "
        "always = ?, decided_by = 'owner' WHERE id = ? AND status = 'waiting'",
        (status, now, choice if approve else None, owner_text, always and approve, proposal_id),
    ).rowcount
    if changed == 0:
        current = get(db, proposal_id)
        raise AlreadyDecided(current.status if current else status, question=question)
    view = get(db, proposal_id)
    if view is None:
        raise LookupError(proposal_id)
    return view


def _approved(row: sqlite3.Row) -> Approved:
    return Approved(
        proposal_id=row["id"],
        choice=row["choice"] or "approve",
        agent_text=None if row["edit_field"] is None else _agent_text(row),
        owner_text=row["owner_text"],
    )


def approved(db: sqlite3.Connection, proposal_id: str) -> Approved | None:
    """How the Owner approved a Proposal of a Task (the button, the agent's and their own text);
    None unless it was approved."""
    row = db.execute(
        "SELECT * FROM proposals WHERE id = ? AND status = 'approved'", (proposal_id,)
    ).fetchone()
    return None if row is None else _approved(row)


def reject_waiting(db: sqlite3.Connection, task_id: str, now: str) -> int:
    """Rejects what a Task still asks the Owner, for the app and not as the Owner's own Reject
    (`decided_by`): its Schedule's next run replaced it (qbot#44). Returns how many waited."""
    return db.execute(
        "UPDATE proposals SET status = 'rejected', decided_at = ?, decided_by = 'app' "
        "WHERE task_id = ? AND status = 'waiting'",
        (now, task_id),
    ).rowcount


@dataclass(frozen=True)
class Taken:
    """An approval the gateway took: how it was approved, and the arguments to run (canonical
    JSON: the agent's, with the Owner's text in the editable field)."""

    approved: Approved
    arguments: str


def take_approval(
    db: sqlite3.Connection, *, task_id: str, thread_id: str, tool: str, arguments: str, now: str
) -> Taken | None:
    """For the gateway, as an approved call is about to run: marks one approved, not yet run
    Proposal of this Task (on its thread) for exactly this call, as the agent proposed it, as run.
    None if the Owner approved none (the app letting an On tool's call through isn't that): a
    later Task of the Conversation never runs an earlier one's approval. A Question's answer may
    be taken again, since handing it over changes nothing: a Task that stopped just after it was
    answered asks for it again as it resumes."""
    row = db.execute(
        "SELECT * FROM proposals WHERE task_id = ? AND thread_id = ? AND tool = ? "
        "AND arguments = ? AND status = 'approved' AND decided_by IS NOT 'app' "
        "AND (ran_at IS NULL OR answer_max IS NOT NULL) "
        # One not taken yet first, oldest first; else the answer taken last.
        "ORDER BY ran_at IS NOT NULL, IIF(ran_at IS NULL, rowid, -rowid) LIMIT 1",
        (task_id, thread_id, tool, arguments),
    ).fetchone()
    if row is None:
        return None
    db.execute("UPDATE proposals SET ran_at = ? WHERE id = ?", (now, row["id"]))
    taken = _approved(row)
    run = arguments
    if row["edit_field"] is not None and taken.edited:
        run = json.dumps(json.loads(arguments) | {row["edit_field"]: row["owner_text"]})
    return Taken(approved=taken, arguments=run)


def give_back_approval(db: sqlite3.Connection, proposal_id: str) -> None:
    """For the gateway, when an approved call that was taken failed: it may run again."""
    db.execute("UPDATE proposals SET ran_at = NULL WHERE id = ?", (proposal_id,))


def proposed_at(db: sqlite3.Connection, proposal_id: str) -> str | None:
    """When a Proposal of a Task was opened: what words like "tomorrow" in it meant then."""
    row = db.execute("SELECT created_at FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    return None if row is None else row["created_at"]
