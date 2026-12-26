"""What a Surface (Slack, Telegram) still has to send the Owner, sent once each, whatever happens
in between:

- a Task's answer (or why it failed), once it ends;
- each Proposal waiting for the Owner, with its buttons;
- a decided Proposal's message, changed to say how it was decided (here, on the web, anywhere);
- a Skill offer under its answer (Draft it / No, Switch / Keep it), and the offer's message
  changed once it is decided;
- that a Schedule's run started, for a Surface that says so (Telegram).

**Which ones:** a Surface has what is due from the Tasks that answer there. One that is a single
private chat with the Owner (`only_place`, Telegram) also shows every other Proposal in the Inbox,
wherever it was asked, and sends nothing to any other place. Another (Slack) also shows what the
app proposed from the Owner's chat words there (`app_proposals.thread`).

**One that doesn't get through** (the same rule for every Surface, ADR-0008):
- The Surface can't be reached (`Unreached`): it is sent again a minute later, and so on until it
  gets through, also after a restart. One that timed out may have arrived, so the Owner may
  rarely see a message twice.
- The Surface refuses the message (anything else raised): the Owner is told there that it is in
  qbot instead (`ElsewhereOut`). If that is refused too, it is logged and counted as sent.

`Delivery.deliver()` works out what is due from the database and hands each item to the
Surface's `send`; a Surface calls it whenever one of its Tasks changes, and its timer job calls
it every tick, so a restart, a Schedule's run or a decision made on the web catches up. The
database remembers what was sent (`surface_tasks.answered`, `surface_messages`), so nothing goes
twice. A Task's progress message is the Surface's own.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.inbox import store as inbox
from qbot.inbox.store import ProposalView
from qbot.skills import proposals as skills
from qbot.skills.proposals import OfferView
from qbot.surfaces import places
from qbot.surfaces.owners import Surface
from qbot.surfaces.words import status_line
from qbot.tasks.service import TaskService, TaskView

log = logging.getLogger("qbot.surfaces")

# How long a message waits before it is sent again when the Surface couldn't be reached.
RESEND_AFTER = timedelta(minutes=1)
SURFACE_NAMES: dict[Surface, str] = {"slack": "Slack", "telegram": "Telegram"}


class Unreached(Exception):
    """The Surface couldn't be reached, or takes nothing from qbot now: nothing was wrong with the
    message, so it is worth sending again."""


@dataclass(frozen=True)
class AnswerOut:
    task: TaskView
    place: str


@dataclass(frozen=True)
class ProposalOut:
    """A Proposal to show with its buttons (`message` None), or a sent one's new words."""

    proposal: ProposalView
    place: str
    message: str | None = None


@dataclass(frozen=True)
class OfferOut:
    """A Skill offer to show with its buttons (`message` None), under the answer it is about
    (`under`, that answer's sent message), or a sent one's new words."""

    offer: OfferView
    place: str
    message: str | None = None
    under: str | None = None


@dataclass(frozen=True)
class RunOut:
    """A run of a Schedule that answers here started. Said once, or not at all."""

    task_id: str
    place: str
    schedule: int
    text: str
    late: bool


@dataclass(frozen=True)
class ElsewhereOut:
    """The Surface wouldn't take `item`: `words` say where in qbot it is."""

    item: AnswerOut | ProposalOut | OfferOut
    words: str

    @property
    def place(self) -> str:
        return self.item.place


type _Owed = AnswerOut | ProposalOut | OfferOut
type Outgoing = _Owed | RunOut | ElsewhereOut
type Send = Callable[[Outgoing], Awaitable[str | None]]
"""Sends an item; returns the sent message's id (the Surface's own string) for a new one. Raises
`Unreached` when the Surface couldn't be reached, anything else when it refused the message."""


class Delivery:
    def __init__(
        self,
        *,
        database: Database,
        tasks: TaskService,
        clock: Clock,
        surface: Surface,
        send: Send,
        only_place: Callable[[], str | None] | None = None,
    ) -> None:
        """`only_place`: the one place a Surface that is a single private chat sends to (None
        while there is none), where every waiting Proposal goes."""
        self._database = database
        self._tasks = tasks
        self._clock = clock
        self._surface: Surface = surface
        self._send = send
        self._only_place = only_place
        self._lock = asyncio.Lock()
        self._watchers: dict[str, asyncio.Task[None]] = {}
        # What couldn't be sent, and when to send it again.
        self._again_at: dict[tuple[str, str], datetime] = {}

    async def deliver(self) -> None:
        """Sends what is due, in order. A Task still at work (a Schedule's run, say) is watched,
        so its Proposals and answer go out as soon as they're there."""
        only = None
        if self._only_place is not None:
            only = self._only_place()
            if only is None:
                return
        async with self._lock:
            # An answer sent can make its offers due: look again, a few times at most.
            for _ in range(3):
                runs, due, working = await asyncio.to_thread(self._due, only)
                for task_id in working:
                    self._watch(task_id)
                for run in runs:
                    await self._say(run)
                now = self._clock()
                due = [item for item in due if self._again_at.get(_key(item), now) <= now]
                if not due:
                    return
                for item in due:
                    # When it goes out, not when Slack or Telegram is done with it and its charts:
                    # a later message continues an answer's Conversation for so long after this.
                    sent_at = self._clock()
                    try:
                        message = await self._get_through(item)
                    except Unreached as unreached:
                        log.warning(
                            "Couldn't reach %s with a %s message: %s",
                            SURFACE_NAMES[self._surface],
                            _kind(item),
                            unreached,
                        )
                        self._again_at[_key(item)] = self._clock() + RESEND_AFTER
                        return
                    self._again_at.pop(_key(item), None)
                    await asyncio.to_thread(self._sent, item, message, sent_at)

    async def _get_through(self, item: _Owed) -> str | None:
        """The sent message's id; None when the Surface wouldn't take it, so the Owner was told
        where it is instead. Raises `Unreached`."""
        try:
            return await self._send(item)
        except Unreached:
            raise
        except Exception:
            log.exception("%s didn't take a %s message", SURFACE_NAMES[self._surface], _kind(item))
        if not isinstance(item, AnswerOut) and item.message is not None:
            return None  # The change of a message that is there already.
        try:
            await self._send(ElsewhereOut(item, self._where_it_is(item)))
        except Unreached:
            raise
        except Exception:
            log.exception("%s didn't take where it is either", SURFACE_NAMES[self._surface])
        return None

    def _where_it_is(self, item: _Owed) -> str:
        name = SURFACE_NAMES[self._surface]
        if isinstance(item, AnswerOut):
            line = status_line(item.task, self._clock())
            return f"{line}. {name} didn't take the answer: it's in qbot's own chat."
        if isinstance(item, ProposalOut):
            question = item.proposal.question
            wanted = "approval" if question is None or question.choicesOnly else "answer"
            where = f"Waiting for your {wanted} in qbot's Inbox"
        else:
            where = "qbot offers a Skill, in its own chat"
        return f"{where}: {name} didn't take its message here."

    async def _say(self, run: RunOut) -> None:
        try:
            await self._send(run)
        except Exception as error:
            log.warning("%s didn't take that a run started: %s", self._surface, error)

    def answered(self, task_id: str) -> bool:
        """Whether the Task's answer was sent, or the Owner told where it is."""
        with self._database.read() as db:
            row = db.execute(
                "SELECT answered FROM surface_tasks WHERE surface = ? AND task_id = ?",
                (self._surface, task_id),
            ).fetchone()
        return row is not None and bool(row["answered"])

    def _watch(self, task_id: str) -> None:
        if task_id in self._watchers:
            return

        async def watch() -> None:
            last = None
            try:
                async for view in self._tasks.watch(task_id, through_waiting=True):
                    if view.status != last and view.status in ("waiting", "done", "failed"):
                        await self.deliver()
                    last = view.status
            except Exception:
                log.exception("Couldn't follow Task %s for %s", task_id, self._surface)
            finally:
                self._watchers.pop(task_id, None)

        self._watchers[task_id] = asyncio.create_task(watch())

    async def aclose(self) -> None:
        watchers = list(self._watchers.values())
        for watcher in watchers:
            watcher.cancel()
        await asyncio.gather(*watchers, return_exceptions=True)

    def _due(self, only: str | None) -> tuple[list[RunOut], list[_Owed], list[str]]:
        """The runs that started, what is due now, and the open Tasks still at work. `only`: the
        one place to send to."""
        with self._database.connect() as db:
            runs = [
                RunOut(run.task_id, run.place, run.schedule, run.text, run.late)
                for run in places.adopt_schedule_runs(db, self._surface, self._clock(), only=only)
            ]
            due: list[_Owed] = [*self._changed(db, only)]
            open_tasks = db.execute(
                "SELECT task_id, place FROM surface_tasks WHERE surface = ? AND answered = 0 "
                "AND (? IS NULL OR place = ?) ORDER BY created_at, rowid",
                (self._surface, only, only),
            ).fetchall()
            waiting_offers = db.execute(
                "SELECT o.id, s.place, s.answer FROM skill_offers o JOIN surface_tasks s "
                "ON s.task_id = o.task_id WHERE s.surface = ? AND s.answered = 1 "
                "AND (? IS NULL OR s.place = ?) "
                "AND o.status = 'waiting' AND NOT EXISTS (SELECT 1 FROM surface_messages m "
                "WHERE m.surface = s.surface AND m.kind = 'offer' AND m.ref = o.id) "
                "ORDER BY o.rowid",
                (self._surface, only, only),
            ).fetchall()
            for row in waiting_offers:
                offer = skills.offer_view(db, row["id"])
                if offer is not None:
                    under = row["answer"] or None
                    due.append(OfferOut(offer=offer, place=row["place"], under=under))
            if only is not None:
                due.extend(
                    ProposalOut(proposal=proposal, place=only)
                    for proposal in inbox.listing(db)
                    if proposal.status == "waiting" and not self._shown(db, proposal.id)
                )
            else:
                due.extend(self._from_chat(db))
        working: list[str] = []
        for row in open_tasks:
            task = self._tasks.get(row["task_id"])
            if task is None:
                continue
            if task.status in ("done", "failed"):
                due.append(AnswerOut(task=task, place=row["place"]))
                continue
            working.append(task.id)
            if task.status == "waiting" and only is None:
                due.extend(self._waiting(task.id, row["place"]))
        return runs, due, working

    def _from_chat(self, db: sqlite3.Connection) -> list[_Owed]:
        """The waiting Proposals the app opened from the Owner's words in this Surface's chat."""
        prefix = places.schedule_thread(self._surface, "")
        rows = db.execute(
            "SELECT id, thread FROM app_proposals WHERE status = 'waiting' "
            "AND substr(thread, 1, ?) = ? ORDER BY created_at, rowid",
            (len(prefix), prefix),
        ).fetchall()
        found = [
            (inbox.get(db, row["id"]), row["thread"][len(prefix) :])
            for row in rows
            if not self._shown(db, row["id"])
        ]
        return [ProposalOut(proposal=p, place=place) for p, place in found if p is not None]

    def _shown(self, db: sqlite3.Connection, proposal_id: str) -> bool:
        row = db.execute(
            "SELECT 1 FROM surface_messages WHERE surface = ? AND kind = 'proposal' AND ref = ?",
            (self._surface, proposal_id),
        ).fetchone()
        return row is not None

    def _changed(self, db: sqlite3.Connection, only: str | None) -> list[_Owed]:
        """Sent Proposals and offers decided since: their messages change."""
        changed: list[_Owed] = []
        rows = db.execute(
            "SELECT m.ref, m.place, m.message FROM surface_messages m "
            "LEFT JOIN proposals p ON p.id = m.ref LEFT JOIN app_proposals a ON a.id = m.ref "
            "WHERE m.surface = ? AND m.kind = 'proposal' AND m.message != '' "
            "AND (? IS NULL OR m.place = ?) AND COALESCE(p.status, a.status) != m.shown "
            "ORDER BY m.rowid",
            (self._surface, only, only),
        ).fetchall()
        for row in rows:
            proposal = inbox.get(db, row["ref"])
            if proposal is not None:
                changed.append(
                    ProposalOut(proposal=proposal, place=row["place"], message=row["message"])
                )
        rows = db.execute(
            "SELECT m.ref, m.place, m.message FROM surface_messages m JOIN skill_offers o "
            "ON o.id = m.ref WHERE m.surface = ? AND m.kind = 'offer' AND m.message != '' "
            "AND (? IS NULL OR m.place = ?) AND o.status != m.shown ORDER BY m.rowid",
            (self._surface, only, only),
        ).fetchall()
        for row in rows:
            offer = skills.offer_view(db, row["ref"])
            if offer is not None:
                changed.append(OfferOut(offer=offer, place=row["place"], message=row["message"]))
        return changed

    def _waiting(self, task_id: str, place: str) -> list[_Owed]:
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT id FROM proposals WHERE task_id = ? AND status = 'waiting' ORDER BY rowid",
                (task_id,),
            ).fetchall()
            found = [inbox.get(db, r["id"]) for r in rows if not self._shown(db, r["id"])]
        return [ProposalOut(proposal=p, place=place) for p in found if p is not None]

    def _sent(self, item: _Owed, message: str | None, now: datetime) -> None:
        with self._database.connect() as db:
            if isinstance(item, AnswerOut):
                db.execute(
                    "UPDATE surface_tasks SET answered = 1, answer = ?, answered_at = ? "
                    "WHERE task_id = ? AND surface = ?",
                    (message or None, timestamp(now), item.task.id, self._surface),
                )
                return
            kind, ref, shown = (
                ("proposal", item.proposal.id, item.proposal.status)
                if isinstance(item, ProposalOut)
                else ("offer", item.offer.id, item.offer.status)
            )
            db.execute(
                "INSERT INTO surface_messages (surface, kind, ref, place, message, shown, sent_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (surface, kind, ref) "
                "DO UPDATE SET shown = excluded.shown",
                (self._surface, kind, ref, item.place, message or "", shown, timestamp(now)),
            )


def _key(item: _Owed) -> tuple[str, str]:
    """What a message is about: what waits to be sent again waits by it."""
    if isinstance(item, AnswerOut):
        return "answer", item.task.id
    if isinstance(item, ProposalOut):
        return "proposal", item.proposal.id
    return "offer", item.offer.id


def _kind(item: _Owed) -> str:
    if isinstance(item, AnswerOut):
        return "answer"
    return "Proposal" if isinstance(item, ProposalOut) else "Skill offer"
