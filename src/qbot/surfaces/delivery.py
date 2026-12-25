"""What a Surface (Slack, Telegram) still has to send about the Tasks that answer there, sent
once each, whatever happens in between:

- a Task's answer (or why it failed), once it ends;
- each Proposal it waits on, with Approve and Reject, while it waits;
- a decided Proposal's message, changed to say how it was decided (here, on the web, anywhere);
- a Skill offer under its answer (Draft it / No, Switch / Keep it), and the offer's message
  changed once it is decided.

`Delivery.deliver()` works out what is due from the database and hands each item to the
Surface's `send`; a Surface calls it whenever one of its Tasks changes, and its timer job calls
it every tick, so a restart, a Schedule's run or a decision made on the web catches up. The
database remembers what was sent (`surface_tasks.answered`, `surface_messages`), so nothing goes
twice. The progress message ("Asked qbot. It's working on it.", edited as it works; Slack
deletes it once the answer is there) is the Surface's own, in memory.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.inbox import store as inbox
from qbot.inbox.store import ProposalView
from qbot.skills import proposals as skills
from qbot.skills.proposals import OfferView
from qbot.surfaces import places
from qbot.surfaces.owners import Surface
from qbot.tasks.service import TaskService, TaskView

log = logging.getLogger("qbot.surfaces")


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


type Outgoing = AnswerOut | ProposalOut | OfferOut
type Send = Callable[[Outgoing], Awaitable[str | None]]
"""Sends an item; returns the sent message's id (the Surface's own string) for a new one."""


class Delivery:
    def __init__(
        self, *, database: Database, tasks: TaskService, clock: Clock, surface: Surface, send: Send
    ) -> None:
        self._database = database
        self._tasks = tasks
        self._clock = clock
        self._surface: Surface = surface
        self._send = send
        self._lock = asyncio.Lock()
        self._watchers: dict[str, asyncio.Task[None]] = {}

    async def deliver(self) -> None:
        """Sends what is due, in order. A send that fails is logged and counted as sent, so a
        message Slack won't take isn't retried every tick. A Task still at work (a Schedule's
        run, say) is watched, so its Proposals and answer go out as soon as they're there."""
        async with self._lock:
            # An answer sent can make its offers due: look again, a few times at most.
            for _ in range(3):
                due, working = await asyncio.to_thread(self._due)
                for task_id in working:
                    self._watch(task_id)
                if not due:
                    return
                for item in due:
                    try:
                        message = await self._send(item)
                    except Exception:
                        log.exception(
                            "Couldn't send a %s message to %s", _kind(item), self._surface
                        )
                        message = ""
                    await asyncio.to_thread(self._sent, item, message, self._clock())

    def reached(self, task_id: str) -> bool:
        """Whether what the Task has to show now got to the Surface: its answer once it was sent,
        else every Proposal it waits on. A send that failed isn't tried again, so a Surface says
        so instead."""
        with self._database.read() as db:
            row = db.execute(
                "SELECT answered, answer FROM surface_tasks WHERE surface = ? AND task_id = ?",
                (self._surface, task_id),
            ).fetchone()
            if row is None or row["answered"]:
                return row is not None and row["answer"] is not None
            lost = db.execute(
                "SELECT 1 FROM proposals p JOIN surface_messages m ON m.ref = p.id "
                "WHERE p.task_id = ? AND p.status = 'waiting' AND m.surface = ? "
                "AND m.kind = 'proposal' AND m.message = ''",
                (task_id, self._surface),
            ).fetchone()
        return lost is None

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

    def _due(self) -> tuple[list[Outgoing], list[str]]:
        """What is due now, and the open Tasks still at work."""
        with self._database.connect() as db:
            places.adopt_schedule_runs(db, self._surface)
            due: list[Outgoing] = [*self._changed(db)]
            open_tasks = db.execute(
                "SELECT task_id, place FROM surface_tasks WHERE surface = ? AND answered = 0 "
                "ORDER BY created_at, rowid",
                (self._surface,),
            ).fetchall()
            waiting_offers = db.execute(
                "SELECT o.id, s.place, s.answer FROM skill_offers o JOIN surface_tasks s "
                "ON s.task_id = o.task_id WHERE s.surface = ? AND s.answered = 1 "
                "AND o.status = 'waiting' AND NOT EXISTS (SELECT 1 FROM surface_messages m "
                "WHERE m.surface = s.surface AND m.kind = 'offer' AND m.ref = o.id) "
                "ORDER BY o.rowid",
                (self._surface,),
            ).fetchall()
            for row in waiting_offers:
                offer = skills.offer_view(db, row["id"])
                if offer is not None:
                    under = row["answer"] or None
                    due.append(OfferOut(offer=offer, place=row["place"], under=under))
        working: list[str] = []
        for row in open_tasks:
            task = self._tasks.get(row["task_id"])
            if task is None:
                continue
            if task.status in ("done", "failed"):
                due.append(AnswerOut(task=task, place=row["place"]))
                continue
            working.append(task.id)
            if task.status == "waiting":
                due.extend(self._waiting(task.id, row["place"]))
        return due, working

    def _changed(self, db: sqlite3.Connection) -> list[Outgoing]:
        """Sent Proposals and offers decided since: their messages change."""
        changed: list[Outgoing] = []
        rows = db.execute(
            "SELECT m.ref, m.place, m.message FROM surface_messages m JOIN proposals p "
            "ON p.id = m.ref WHERE m.surface = ? AND m.kind = 'proposal' AND m.message != '' "
            "AND p.status != m.shown ORDER BY m.rowid",
            (self._surface,),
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
            "AND o.status != m.shown ORDER BY m.rowid",
            (self._surface,),
        ).fetchall()
        for row in rows:
            offer = skills.offer_view(db, row["ref"])
            if offer is not None:
                changed.append(OfferOut(offer=offer, place=row["place"], message=row["message"]))
        return changed

    def _waiting(self, task_id: str, place: str) -> list[Outgoing]:
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT p.id FROM proposals p WHERE p.task_id = ? AND p.status = 'waiting' "
                "AND NOT EXISTS (SELECT 1 FROM surface_messages m WHERE m.surface = ? "
                "AND m.kind = 'proposal' AND m.ref = p.id) ORDER BY p.rowid",
                (task_id, self._surface),
            ).fetchall()
            found = [inbox.get(db, row["id"]) for row in rows]
        return [ProposalOut(proposal=p, place=place) for p in found if p is not None]

    def _sent(self, item: Outgoing, message: str | None, now: datetime) -> None:
        with self._database.connect() as db:
            if isinstance(item, AnswerOut):
                db.execute(
                    "UPDATE surface_tasks SET answered = 1, answer = ? "
                    "WHERE task_id = ? AND surface = ?",
                    (message or None, item.task.id, self._surface),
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


def _kind(item: Outgoing) -> str:
    if isinstance(item, AnswerOut):
        return "answer"
    return "Proposal" if isinstance(item, ProposalOut) else "Skill offer"
