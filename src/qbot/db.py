"""The app's one SQLite database (ADR-0002) and its migrations.

Many writers share the file: requests (in worker threads), the gateway's checkpoint saves and the
Tasks (on the event loop), later the timer. So that none of them ever meets "database is locked":

- **A write transaction takes the write lock when it begins** (`BEGIN IMMEDIATE`), waiting for
  any other writer up to the busy timeout. One that took a read snapshot first and wrote later
  could be refused at once, timeout or not, if another writer committed in between.
- **Nothing waits for the lock on the event loop's thread.** That would freeze the loop, and the
  writer it waits for may need the loop to let go (FastAPI commits a request's `DbDep` transaction
  through it): both then sit out the timeout. So async code writes in
  `async with database.transaction()`, which waits for the lock in a worker thread. Once it holds
  the lock nothing waits, so its statements and its commit run on the loop: giving the lock back
  must never need a worker thread, as those may all be busy waiting for the lock. It may read
  with `read()`: in WAL mode a reader never waits.
- Sync code (a `def` route, a worker thread, startup) uses `connect()`. It refuses to run on an
  event loop's thread (`BlockingOnTheEventLoop`), so a slip fails in tests rather than deadlocking.
- A transaction holding the lock, or waiting for it, longer than `SLOW_LOCK_SECONDS` is logged
  (`qbot.db`), naming where it began; one that gives up names who held the lock.
"""

import asyncio
import hashlib
import logging
import sqlite3
import sys
import threading
import time
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

_TRACKING_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    id TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


ON_THE_EVENT_LOOP = (
    "Database.connect() waits for SQLite's write lock, so it can't run on the event loop: use "
    "`async with database.transaction()` there, or `read()` to read (see qbot.db)."
)


log = logging.getLogger(__name__)

# Holding the write lock, or waiting for it, longer than this is logged with who held it.
SLOW_LOCK_SECONDS = 1.0


@dataclass(frozen=True)
class _Holder:
    conn: int  # id() of the connection holding it
    where: str
    since: float


# Who holds each database file's write lock in this process, and since when (for the log).
_holders: dict[str, _Holder] = {}
_holders_lock = threading.Lock()
_QBOT_DB = __file__


def _caller() -> str:
    """The first frame outside this module and the standard library: who wants the lock."""
    frame = sys._getframe(1)  # pyright: ignore[reportPrivateUsage]
    while frame is not None:
        name = frame.f_code.co_filename
        if name != _QBOT_DB and ("/qbot/" in name or "/tests/" in name):
            return f"{name.rsplit('/src/', 1)[-1]}:{frame.f_lineno} {frame.f_code.co_name}"
        frame = frame.f_back
    return "unknown"


def _holding(path: str) -> str:
    with _holders_lock:
        holder = _holders.get(path)
    if holder is None:
        return "another process, or none now"
    return f"{holder.where}, for {time.monotonic() - holder.since:.1f}s"


class BlockingOnTheEventLoop(RuntimeError):
    """Code on the event loop asked for a blocking write transaction (`qbot.db`)."""


def _on_the_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class MigrationError(RuntimeError):
    """A migration failed or was edited after it ran. qbot doesn't start."""


def _bundled_migrations() -> Traversable:
    return files("qbot.migrations")


class _Handoff:
    """A connection passed from the worker thread that took the lock to the coroutine waiting for
    it, or given back by the thread if that coroutine was cancelled meanwhile."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.abandoned = False
        self.conn: sqlite3.Connection | None = None


class Database:
    """Opens connections to the database file and brings its schema up to date.

    `migrations` is the folder of `.sql` files (qbot's own by default; tests pass their own).
    """

    def __init__(self, path: Path, migrations: Traversable | Path | None = None) -> None:
        self.path = path
        self._migrations = migrations if migrations is not None else _bundled_migrations()

    def _open(self) -> sqlite3.Connection:
        """A connection whose transactions are only the ones `qbot.db` begins itself."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, autocommit=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        # What the Owner deletes is overwritten in the file, not only unlisted.
        conn.execute("PRAGMA secure_delete = ON")
        return conn

    def _begin(self, mode: str, where: str | None = None) -> sqlite3.Connection:
        conn = self._open()
        writes = mode == "IMMEDIATE"
        where = where or (_caller() if writes else "")
        asked = time.monotonic()
        try:
            conn.execute(f"BEGIN {mode}")
        except BaseException as error:
            conn.close()
            if writes and isinstance(error, sqlite3.OperationalError):
                log.warning(
                    "%s gave up on the write lock after %.1fs; it is held by %s",
                    where, time.monotonic() - asked, _holding(str(self.path)),
                )  # fmt: skip
            raise
        if writes:
            got = time.monotonic()
            if got - asked > SLOW_LOCK_SECONDS:
                log.warning("%s waited %.1fs for the write lock", where, got - asked)
            with _holders_lock:
                _holders[str(self.path)] = _Holder(id(conn), where, got)
        return conn

    def _finish(self, conn: sqlite3.Connection, *, commit: bool) -> None:
        """Ends the transaction. It never waits: a write transaction holds the lock already."""
        try:
            if conn.in_transaction:
                conn.execute("COMMIT" if commit else "ROLLBACK")
        finally:
            with _holders_lock:
                holder = _holders.get(str(self.path))
                if holder is not None and holder.conn == id(conn):
                    del _holders[str(self.path)]
                else:
                    holder = None
            conn.close()
        if holder is not None and time.monotonic() - holder.since > SLOW_LOCK_SECONDS:
            log.warning(
                "%s held the write lock for %.1fs: every other writer waited for it",
                holder.where, time.monotonic() - holder.since,
            )  # fmt: skip

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        """A write transaction, holding the write lock from its start: committed when the block
        ends, rolled back on error. It may wait for the lock, so never use it on the event loop
        (use `transaction()` there): it raises `BlockingOnTheEventLoop` if called there."""
        if _on_the_event_loop():
            raise BlockingOnTheEventLoop(ON_THE_EVENT_LOOP)
        conn = self._begin("IMMEDIATE")
        try:
            yield conn
        except BaseException:
            self._finish(conn, commit=False)
            raise
        self._finish(conn, commit=True)

    @contextmanager
    def read(self) -> Generator[sqlite3.Connection]:
        """A read-only transaction: one snapshot, never waiting for a writer. Safe anywhere. A
        write in it fails at once ("attempt to write a readonly database") rather than wait."""
        conn = self._begin("DEFERRED")
        conn.execute("PRAGMA query_only = ON")
        try:
            yield conn
        finally:
            self._finish(conn, commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[sqlite3.Connection]:
        """`connect()` for async code: the lock is waited for in a worker thread, so the event
        loop never waits. Holding it, nothing in the transaction waits, so the block's own
        statements and the commit run on the loop: giving the lock back never needs a worker
        thread, which may all be taken by writers waiting for it. Keep it short, since every
        other writer waits for it."""
        handoff = _Handoff()
        where = _caller()

        def begin() -> sqlite3.Connection | None:
            conn = self._begin("IMMEDIATE", where)
            with handoff.lock:
                if not handoff.abandoned:
                    handoff.conn = conn
                    return conn
            # Its caller was cancelled while it waited: give the lock back here, since the
            # event loop may be gone by now.
            self._finish(conn, commit=False)
            return None

        try:
            conn = await asyncio.to_thread(begin)
        except asyncio.CancelledError:
            with handoff.lock:
                handoff.abandoned = True
                taken, handoff.conn = handoff.conn, None
            if taken is not None:
                self._finish(taken, commit=False)
            raise
        if conn is None:  # Only when abandoned, which raised above.
            raise asyncio.CancelledError
        try:
            yield conn
        except BaseException:
            self._finish(conn, commit=False)
            raise
        self._finish(conn, commit=True)

    def applied_migrations(self) -> list[str]:
        with self.connect() as conn:
            conn.execute(_TRACKING_TABLE)
            return [
                row["id"] for row in conn.execute("SELECT id FROM schema_migrations ORDER BY id")
            ]

    def migrate(self) -> list[str]:
        """Applies each migration not yet applied, in its own transaction. Returns their ids."""
        sources = sorted(
            (entry for entry in self._migrations.iterdir() if entry.name.endswith(".sql")),
            key=lambda entry: entry.name,
        )
        ran: list[str] = []
        conn = self._open()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(_TRACKING_TABLE)
            for source in sources:
                if self._apply(conn, source.name, source.read_text(encoding="utf-8")):
                    ran.append(source.name)
        finally:
            conn.close()
        return ran

    @staticmethod
    def _apply(conn: sqlite3.Connection, name: str, sql: str) -> bool:
        checksum = hashlib.sha256(sql.encode()).hexdigest()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT checksum FROM schema_migrations WHERE id = ?", (name,)
            ).fetchone()
            if row is not None:
                conn.execute("ROLLBACK")
                if row["checksum"] != checksum:
                    raise MigrationError(
                        f"Migration {name} changed after it ran. Add a new migration instead."
                    )
                return False
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (id, checksum, applied_at) VALUES (?, ?, ?)",
                (name, checksum, datetime.now(UTC).isoformat(timespec="seconds")),
            )
            conn.execute("COMMIT")
        except sqlite3.Error as error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {name} failed: {error}") from error
        return True
