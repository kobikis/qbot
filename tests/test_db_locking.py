"""A request that changes something can't fail with "database is locked" because a Task wrote in
between its read and its write: the session check reads on a connection of its own, and a route
that reads before it writes takes the write lock when its transaction begins."""

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qbot.db import Database


@pytest.fixture
def database(tmp_path: Path) -> Database:
    db = Database(tmp_path / "qbot.db")
    db.migrate()
    return db


def _write_elsewhere(database: Database) -> None:
    with database.connect() as other:
        other.execute("INSERT INTO secrets (name, updated_at) VALUES ('other', 'now')")


def test_a_read_then_write_transaction_fails_if_another_write_came_between(
    database: Database,
) -> None:
    def read_then_write() -> None:
        with database.connect() as conn:
            conn.execute("SELECT count(*) FROM secrets").fetchone()
            _write_elsewhere(database)
            conn.execute("INSERT INTO secrets (name, updated_at) VALUES ('mine', 'now')")

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        read_then_write()


def test_a_writing_transaction_holds_the_lock_from_its_start(database: Database) -> None:
    done = threading.Event()
    with database.connect(immediate=True) as conn:
        conn.execute("SELECT count(*) FROM secrets").fetchone()
        other = threading.Thread(target=lambda: (_write_elsewhere(database), done.set()))
        other.start()
        # The other writer waits for this transaction instead of slipping in between.
        assert not done.wait(0.3)
        conn.execute("INSERT INTO secrets (name, updated_at) VALUES ('mine', 'now')")
    other.join(timeout=10)

    assert done.is_set()
    with database.connect() as conn:
        names = {row["name"] for row in conn.execute("SELECT name FROM secrets")}
    assert names == {"mine", "other"}


def test_a_changing_request_writes_while_tasks_keep_writing(owner: TestClient) -> None:
    app: Any = owner.app
    database: Database = app.state.database
    stop = threading.Event()

    def busy_task() -> None:
        while not stop.is_set():
            with database.connect() as other:
                other.execute("INSERT OR REPLACE INTO secrets (name, updated_at) VALUES ('t', 'x')")

    writer = threading.Thread(target=busy_task)
    writer.start()
    try:
        statuses = [
            owner.put("/api/model", json={"provider": "anthropic", "taskBudgetUsd": 2}).status_code
            for _ in range(40)
        ]
    finally:
        stop.set()
        writer.join(timeout=10)

    assert set(statuses) == {200}
