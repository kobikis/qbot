"""The app's one SQLite database (ADR-0002) and its migrations."""

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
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


class MigrationError(RuntimeError):
    """A migration failed or was edited after it ran. qbot doesn't start."""


def _bundled_migrations() -> Traversable:
    return files("qbot.migrations")


class Database:
    """Opens connections to the database file and brings its schema up to date.

    `migrations` is the folder of `.sql` files (qbot's own by default; tests pass their own).
    """

    def __init__(self, path: Path, migrations: Traversable | Path | None = None) -> None:
        self.path = path
        self._migrations = migrations if migrations is not None else _bundled_migrations()

    def _open(self, *, autocommit: bool) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = (
            sqlite3.connect(self.path, autocommit=True, check_same_thread=False)
            if autocommit
            # sqlite3's default (legacy) transaction control: BEGIN IMMEDIATE before a write.
            else sqlite3.connect(self.path, isolation_level="IMMEDIATE", check_same_thread=False)
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        """A connection in a transaction: committed when the block ends, rolled back on error.

        The transaction begins at the block's first write, with BEGIN IMMEDIATE (reads before it
        see the latest commit). A block that reads and then writes, such as a request that checks
        the session first, so waits its turn (up to the busy timeout) when a running Task writes
        between the two, instead of failing with "database is locked" as a deferred transaction
        whose snapshot went stale would.
        """
        conn = self._open(autocommit=False)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Generator[sqlite3.Connection]:
        """A connection in a write transaction (`BEGIN IMMEDIATE`): it takes the write lock first,
        waiting for it, so a read and then a write in it can't fail because someone else (a Task's
        checkpoint) wrote in between. Committed when the block ends, rolled back on error."""
        conn = self._open(autocommit=True)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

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
        conn = self._open(autocommit=True)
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
