"""A Schedule asked for in chat is an app-made Proposal (`qbot.inbox.store.AppProposalKind`): the
Owner approves or rejects it in the Inbox, or with the buttons on Slack or Telegram."""

import sqlite3
from datetime import datetime

from qbot.inbox.store import AppProposalKind, DecisionRefused
from qbot.schedules.rules import ScheduleError


def _decided(db: sqlite3.Connection, ref: str, approved: bool, now: str) -> None:
    from qbot.schedules import service

    try:
        service.decided(db, int(ref), approved, datetime.fromisoformat(now))
    except ScheduleError as refused:
        raise DecisionRefused(str(refused)) from None


SCHEDULE_KIND = AppProposalKind(id="schedule", label="Schedule", decided=_decided)

kinds = [SCHEDULE_KIND]
