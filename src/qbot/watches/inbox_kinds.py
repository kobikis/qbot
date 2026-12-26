"""A watch asked for in chat is an app-made Proposal (`qbot.inbox.store.AppProposalKind`): the
Owner approves or rejects it in the Inbox, or with the buttons on Slack or Telegram."""

import sqlite3

from qbot.inbox.store import AppProposalKind


def _decided(db: sqlite3.Connection, ref: str, approved: bool, now: str) -> None:
    from qbot.watches import service

    service.decided(db, ref, approved, now)


WATCH_KIND = AppProposalKind(id="watch", label="Watch", decided=_decided)

kinds = [WATCH_KIND]
