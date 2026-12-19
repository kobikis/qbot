"""The app's shared FastAPI dependencies: settings, the database, the clock and the secret store.

An area's routes take these as parameters (`db: DbDep`). Tests swap a provider with
`app.dependency_overrides`, or pass a fake to `create_app`.
"""

import sqlite3
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request

from qbot.db import Database
from qbot.secret_store import SecretStore
from qbot.settings import Settings

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_db(database: Annotated[Database, Depends(get_database)]) -> Iterator[sqlite3.Connection]:
    """A connection in a transaction for one request: committed before the response goes out, so
    the browser's next request sees what this one wrote (a new session, say)."""
    with database.connect() as conn:
        yield conn


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_secret_store(request: Request) -> SecretStore:
    return request.app.state.secret_store


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[sqlite3.Connection, Depends(get_db, scope="function")]
ClockDep = Annotated[Clock, Depends(get_clock)]
SecretStoreDep = Annotated[SecretStore, Depends(get_secret_store)]


def timestamp(moment: datetime) -> str:
    """How times are stored: UTC ISO 8601 to the second, so they sort as text."""
    return moment.astimezone(UTC).isoformat(timespec="seconds")


@contextmanager
def writing(db: sqlite3.Connection) -> Generator[None]:
    """Wrap a route's writes in it, with `DbDep`'s connection. They run in a transaction of their
    own, committed when the block ends, so the write lock is held only that long:
    - what the request did before is committed first. The session check has read, and a SQLite
      transaction that has read can't write once another connection has committed: it fails at
      once as "database is locked". A fresh one whose first statement writes waits instead;
    - it commits in the route's own thread, not at the dependency's teardown, which waits for the
      event loop, where the gateway may itself be waiting for the lock.
    """
    if db.in_transaction:
        db.commit()
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    db.commit()
