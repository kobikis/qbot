"""Save as skill and a Schedule's suggestion (ported from software-factory's
assistant-skill-proposals.ts, #264).

- **Save as skill**: the Owner presses Save as skill under an answer (or says `save as skill
  [name]` in Slack or Telegram), and `save_as_skill` starts an ordinary Task, "save as skill",
  that drafts a SKILL.md from that Task's request and answer. Its system prompt carries the
  drafting rules and the request and answer as data (`qbot.skills.task_prompt`). It proposes the
  draft with `propose_skill` (`qbot.skills.gateway_tools`): the app checks it strictly and the
  Inbox shows it whole; Approve adds it to Skills, enabled.
- **A Schedule's suggestion**: when a Schedule's run ends answered and it is the Schedule's 5th
  answered run, and none of its runs read a Skill and its text asks for none, the app offers once,
  under that answer, to save the Schedule's request as a Skill (Draft it / No). Draft it starts a
  drafting Task from the Schedule's own text and that run's answer. Once its Skill is approved,
  the drafting Task's answer offers to switch the Schedule's text to "Use the <name> skill"
  (Switch / Keep it).

Nothing reaches the library, or a Schedule, without the Owner. The words here are the same on
every Surface; Slack and Telegram (#20, #21) call `save_as_skill`, `decide_offer` and
`offer_view` as the web's routes do.
"""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from qbot.db import Database
from qbot.deps import timestamp
from qbot.gateway import private_reads
from qbot.schedules import service as schedules
from qbot.schedules.rules import ScheduleError
from qbot.skills import library
from qbot.skills.drafts import (
    KEBAB,
    NAME_LIMIT,
    SUGGESTION_RUNS,
    asks_for_skill,
    save_as_skill_text,
    skill_draft_prompt,
    use_skill_text,
)

if TYPE_CHECKING:
    # Only for annotations: the gateway's tools import this module, and the Tasks import the
    # gateway.
    from qbot.tasks.service import TaskService, TaskView

SAVE_AS_SKILL = "Save as skill"
NO_SUCH_ANSWER = "There's no such answer to save as a Skill."
DRAFTS_ALREADY = "That Task drafts a Skill already."
NOT_ANSWERED = "That Task hasn't answered yet: save it as a Skill once it has."
FAILED = "That Task failed, so there's no answer to save as a Skill."
BAD_NAME = (
    "A Skill's name is lowercase letters, digits and hyphens, like flight-check, at most 64 "
    "characters."
)
NO_SUCH_OFFER = "There's no such offer."
DECIDED = "That's decided already."
OFFERS_SHOWN = 100

type OfferKind = Literal["draft", "switch"]
type OfferStatus = Literal["waiting", "accepted", "declined"]

BUTTONS: dict[OfferKind, tuple[str, str]] = {
    "draft": ("Draft it", "No"),
    "switch": ("Switch", "Keep it"),
}


class SaveRefused(Exception):
    """Why an answer can't be saved as a Skill now, in the Owner's words."""


class OfferRefused(Exception):
    def __init__(self, words: str, status: int = 400) -> None:
        super().__init__(words)
        self.status = status


@dataclass(frozen=True)
class Draft:
    """A drafting Task: the Task it learns from, the request, the name asked for, the
    Schedule."""

    task_id: str
    source_task_id: str
    request: str
    name: str | None
    schedule: int | None


def draft_of(db: sqlite3.Connection, task_id: str) -> Draft | None:
    row = db.execute("SELECT * FROM skill_drafts WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    return Draft(
        row["task_id"], row["source_task_id"], row["request"], row["name"], row["schedule"]
    )


def drafting_prompt(db: sqlite3.Connection, task_id: str) -> str | None:
    """The drafting words for a drafting Task's system prompt; None for any other Task."""
    draft = draft_of(db, task_id)
    if draft is None:
        return None
    row = db.execute("SELECT answer FROM tasks WHERE id = ?", (draft.source_task_id,)).fetchone()
    answer = row["answer"] if row is not None and row["answer"] is not None else ""
    return skill_draft_prompt(request=draft.request, answer=answer, name=draft.name)


def _start_draft(
    database: Database,
    tasks: TaskService,
    *,
    source_task_id: str,
    request: str,
    name: str | None,
    schedule: int | None,
) -> TaskView:
    """Starts the drafting Task (call it on the event loop). Nothing awaits between the start and
    the record, so its run can't read its prompt before the app knows it drafts. Its prompt
    carries the source's answer, so it starts as having read what the source read (ADR-0004)."""
    task = tasks.start(save_as_skill_text(name))
    with database.connect() as db:
        db.execute(
            "INSERT INTO skill_drafts (task_id, source_task_id, request, name, schedule) "
            "VALUES (?, ?, ?, ?, ?)",
            (task.id, source_task_id, request, name, schedule),
        )
        private_reads.carry(db, source_task=source_task_id, task=task.id)
    return task


def save_as_skill(
    database: Database, tasks: TaskService, *, task_id: str, name: str | None = None
) -> TaskView:
    """`save as skill [name]` under the Task `task_id`: starts a Task that drafts a Skill from
    its request and answer (call it on the event loop). `SaveRefused` says why not."""
    if name is not None and (not KEBAB.match(name) or len(name) > NAME_LIMIT):
        raise SaveRefused(BAD_NAME)
    source = tasks.get(task_id)
    if source is None:
        raise SaveRefused(NO_SUCH_ANSWER)
    with database.connect() as db:
        if draft_of(db, task_id) is not None:
            raise SaveRefused(DRAFTS_ALREADY)
    if source.status == "failed":
        raise SaveRefused(FAILED)
    if source.status != "done" or source.answer is None:
        raise SaveRefused(NOT_ANSWERED)
    return _start_draft(
        database, tasks, source_task_id=task_id, request=source.text, name=name, schedule=None
    )


# --- Offers under an answer ---


class OfferView(BaseModel):
    id: str
    taskId: str
    kind: OfferKind
    status: OfferStatus
    schedule: int
    skill: str | None
    draftTaskId: str | None
    # The words every Surface shows, and its two buttons' labels.
    line: str
    yes: str
    no: str


def offer_line(kind: OfferKind, status: OfferStatus, schedule: int, skill: str | None) -> str:
    """The words for an offer: the question while it waits, then what the Owner chose."""
    if kind == "draft":
        if status == "accepted":
            return f"Drafting a Skill from schedule #{schedule}'s request."
        if status == "declined":
            return f"Not saving schedule #{schedule}'s request as a Skill."
        return "Save this schedule's request as a Skill?"
    text = use_skill_text(skill or "")
    if status == "accepted":
        return f'Schedule #{schedule} now asks: "{text}".'
    if status == "declined":
        return f"Schedule #{schedule} keeps its text."
    return f'Switch schedule #{schedule}\'s text to "{text}"?'


def _offer(row: sqlite3.Row) -> OfferView:
    yes, no = BUTTONS[row["kind"]]
    return OfferView(
        id=row["id"],
        taskId=row["task_id"],
        kind=row["kind"],
        status=row["status"],
        schedule=row["schedule"],
        skill=row["skill"],
        draftTaskId=row["draft_task_id"],
        line=offer_line(row["kind"], row["status"], row["schedule"], row["skill"]),
        yes=yes,
        no=no,
    )


def offer_view(db: sqlite3.Connection, offer_id: str) -> OfferView | None:
    row = db.execute("SELECT * FROM skill_offers WHERE id = ?", (offer_id,)).fetchone()
    return None if row is None else _offer(row)


def offers(db: sqlite3.Connection) -> list[OfferView]:
    """The latest offers, oldest first, for the chat to show under their answers."""
    rows = db.execute(
        "SELECT * FROM (SELECT rowid AS seq, * FROM skill_offers ORDER BY seq DESC LIMIT ?) "
        "ORDER BY seq",
        (OFFERS_SHOWN,),
    ).fetchall()
    return [_offer(row) for row in rows]


def drafting_tasks(db: sqlite3.Connection) -> list[str]:
    """The latest drafting Tasks: no Save as skill under them."""
    rows = db.execute(
        "SELECT task_id FROM (SELECT rowid AS seq, task_id FROM skill_drafts "
        "ORDER BY seq DESC LIMIT ?) ORDER BY seq",
        (OFFERS_SHOWN,),
    ).fetchall()
    return [row["task_id"] for row in rows]


def _open_offer(
    db: sqlite3.Connection,
    now: datetime,
    *,
    task_id: str,
    kind: OfferKind,
    schedule: int,
    skill: str | None = None,
) -> None:
    db.execute(
        "INSERT INTO skill_offers (id, task_id, kind, status, schedule, skill, created_at) "
        "VALUES (?, ?, ?, 'waiting', ?, ?, ?)",
        (uuid.uuid4().hex, task_id, kind, schedule, skill, timestamp(now)),
    )


def suggest_after_run(db: sqlite3.Connection, now: datetime, task_id: str) -> None:
    """After a Task answered: if it is a Schedule's 5th answered run (or later) and the Schedule
    has had no suggestion, reads no Skill and asks for none, offers under it to save the
    Schedule's request as a Skill."""
    library.begin_write(db)
    run = schedules.run_of(db, task_id)
    if run is None or not schedules.exists(db, run.schedule):
        return
    if asks_for_skill(schedules.get(db, run.schedule).text):
        return
    offered = db.execute(
        "SELECT 1 FROM skill_offers WHERE schedule = ? AND kind = 'draft'", (run.schedule,)
    ).fetchone()
    if offered is not None:
        return
    runs = db.execute(
        "SELECT r.task_id, t.status FROM schedule_runs r JOIN tasks t ON t.id = r.task_id "
        "WHERE r.schedule = ?",
        (run.schedule,),
    ).fetchall()
    if library.used(db, [row["task_id"] for row in runs]):
        return
    if sum(1 for row in runs if row["status"] == "done") < SUGGESTION_RUNS:
        return
    _open_offer(db, now, task_id=task_id, kind="draft", schedule=run.schedule)


def offer_switch(db: sqlite3.Connection, now: datetime, task_id: str, skill: str) -> None:
    """Once a Skill drafted for a Schedule's suggestion is added: under the drafting Task's
    answer, the offer to switch the Schedule to it."""
    draft = draft_of(db, task_id)
    if draft is None or draft.schedule is None or not schedules.exists(db, draft.schedule):
        return
    _open_offer(db, now, task_id=task_id, kind="switch", schedule=draft.schedule, skill=skill)


@dataclass(frozen=True)
class Decided:
    offer: OfferView
    task: TaskView | None = None


def decide_offer(
    database: Database, tasks: TaskService, now: datetime, offer_id: str, *, accept: bool
) -> Decided:
    """The Owner's yes or no on an offer (call it on the event loop): Draft it starts a drafting
    Task; Switch changes the Schedule's text. `OfferRefused` says why not."""
    with database.write() as db:
        offer = offer_view(db, offer_id)
        if offer is None:
            raise OfferRefused(NO_SUCH_OFFER, 404)
        if offer.status != "waiting":
            raise OfferRefused(DECIDED, 409)
        status: OfferStatus = "accepted" if accept else "declined"
        if accept and offer.kind == "switch":
            try:
                current = schedules.get(db, offer.schedule)
                schedules.edit(
                    db,
                    now,
                    offer.schedule,
                    text=use_skill_text(offer.skill or ""),
                    rule=current.rule,
                    skip_if=current.skip_if,
                )
            except ScheduleError as refused:
                raise OfferRefused(str(refused)) from None
        request: str | None = None
        answer_task: TaskView | None = None
        if accept and offer.kind == "draft":
            if not schedules.exists(db, offer.schedule):
                raise OfferRefused(str(schedules.NoSuchSchedule()))
            # The Schedule's own text, as the Owner wrote it, is what the Skill learns to answer.
            request = schedules.get(db, offer.schedule).text
        db.execute(
            "UPDATE skill_offers SET status = ?, decided_at = ? WHERE id = ?",
            (status, timestamp(now), offer_id),
        )
    if request is not None:
        answer_task = _start_draft(
            database,
            tasks,
            source_task_id=offer.taskId,
            request=request,
            name=None,
            schedule=offer.schedule,
        )
        with database.connect() as db:
            db.execute(
                "UPDATE skill_offers SET draft_task_id = ? WHERE id = ?", (answer_task.id, offer_id)
            )
    with database.connect() as db:
        decided = offer_view(db, offer_id)
    return Decided(offer=decided or offer, task=answer_task)
