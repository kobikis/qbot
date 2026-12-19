import sqlite3
import threading
import time
from pathlib import Path

import pytest

from qbot.db import Database, MigrationError
from qbot.settings import Settings
from support.clients import local_client


def _migrations(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (folder / name).write_text(sql)
    return folder


def test_migrations_apply_in_order_and_record_what_ran(tmp_path: Path) -> None:
    source = _migrations(
        tmp_path / "m",
        {
            "0002_b_more.sql": "ALTER TABLE a ADD COLUMN extra TEXT;",
            "0001_a_first.sql": "CREATE TABLE a (id INTEGER PRIMARY KEY);",
        },
    )
    db = Database(tmp_path / "qbot.db", migrations=source)

    assert db.migrate() == ["0001_a_first.sql", "0002_b_more.sql"]
    assert db.applied_migrations() == ["0001_a_first.sql", "0002_b_more.sql"]
    with db.connect() as conn:
        conn.execute("INSERT INTO a (extra) VALUES ('x')")


def test_migrating_again_changes_nothing(tmp_path: Path) -> None:
    source = _migrations(tmp_path / "m", {"0001_a.sql": "CREATE TABLE a (id INTEGER);"})
    db = Database(tmp_path / "qbot.db", migrations=source)
    db.migrate()

    assert db.migrate() == []
    assert Database(tmp_path / "qbot.db", migrations=source).migrate() == []


def test_a_migration_merged_later_runs_even_if_it_sorts_earlier(tmp_path: Path) -> None:
    source = _migrations(tmp_path / "m", {"0002_notes_x.sql": "CREATE TABLE x (id INTEGER);"})
    db = Database(tmp_path / "qbot.db", migrations=source)
    db.migrate()
    _migrations(source, {"0002_inbox_y.sql": "CREATE TABLE y (id INTEGER);"})

    assert db.migrate() == ["0002_inbox_y.sql"]


def test_a_failing_migration_leaves_nothing_behind(tmp_path: Path) -> None:
    source = _migrations(
        tmp_path / "m",
        {"0001_a.sql": "CREATE TABLE a (id INTEGER);\nCREATE TABLE broken (;"},
    )
    db = Database(tmp_path / "qbot.db", migrations=source)

    with pytest.raises(MigrationError, match=r"0001_a\.sql"):
        db.migrate()
    assert db.applied_migrations() == []
    with db.connect() as conn, pytest.raises(sqlite3.OperationalError):
        conn.execute("SELECT * FROM a")


def test_an_edited_migration_is_refused(tmp_path: Path) -> None:
    source = _migrations(tmp_path / "m", {"0001_a.sql": "CREATE TABLE a (id INTEGER);"})
    db = Database(tmp_path / "qbot.db", migrations=source)
    db.migrate()
    _migrations(source, {"0001_a.sql": "CREATE TABLE a (id INTEGER, b TEXT);"})

    with pytest.raises(MigrationError, match=r"0001_a\.sql changed after it ran"):
        db.migrate()


def test_full_text_search_is_available(tmp_path: Path) -> None:
    source = _migrations(
        tmp_path / "m",
        {"0001_fts.sql": "CREATE VIRTUAL TABLE docs USING fts5(title, body);"},
    )
    db = Database(tmp_path / "qbot.db", migrations=source)
    db.migrate()

    with db.connect() as conn:
        conn.execute("INSERT INTO docs VALUES ('Milk', 'buy oat milk on Friday')")
        rows = conn.execute("SELECT title FROM docs WHERE docs MATCH 'oat'").fetchall()

    assert [row["title"] for row in rows] == ["Milk"]


def test_the_app_migrates_its_database_on_start(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")

    with local_client(settings):
        pass
    with local_client(settings):
        pass

    applied = Database(settings.db_path).applied_migrations()
    assert "0001_auth.sql" in applied
    assert len(applied) == len(set(applied))


def test_a_read_then_a_write_waits_for_another_writer_instead_of_failing(tmp_path: Path) -> None:
    # A request checks the session, then writes, while a running Task commits in between: the
    # request must wait its turn, not fail with "database is locked".
    database = Database(tmp_path / "qbot.db", migrations=_migrations(tmp_path / "m", {}))
    database.migrate()
    with database.connect() as db:
        db.execute("CREATE TABLE counter (n INTEGER)")
        db.execute("INSERT INTO counter VALUES (0)")

    def task_writes() -> None:
        with database.connect() as task:
            task.execute("UPDATE counter SET n = n + 1")

    task = threading.Thread(target=task_writes)
    with database.connect() as db:
        db.execute("SELECT n FROM counter").fetchone()
        task.start()
        time.sleep(0.05)  # The Task's write waits for this transaction.
        db.execute("UPDATE counter SET n = n + 10")
    task.join(5)

    with database.connect() as db:
        assert db.execute("SELECT n FROM counter").fetchone()[0] == 11


def test_a_write_transaction_holds_the_write_lock_from_its_start(tmp_path: Path) -> None:
    # So a read and then a write in it can't fail because someone else wrote in between.
    database = Database(tmp_path / "qbot.db", migrations=tmp_path / "none")
    (tmp_path / "none").mkdir()
    database.migrate()
    with database.connect() as db:
        db.execute("SELECT count(*) FROM schema_migrations").fetchone()
        other = sqlite3.connect(database.path, timeout=0)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("INSERT INTO schema_migrations VALUES ('x', 'y', 'z')")
        other.close()
        db.execute("INSERT INTO schema_migrations VALUES ('a', 'b', 'c')")

    assert database.applied_migrations() == ["a"]


def test_a_write_transaction_that_fails_leaves_nothing(tmp_path: Path) -> None:
    database = Database(tmp_path / "qbot.db", migrations=tmp_path / "none")
    (tmp_path / "none").mkdir()
    database.migrate()

    def fail_after_writing() -> None:
        with database.connect() as db:
            db.execute("INSERT INTO schema_migrations VALUES ('a', 'b', 'c')")
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail_after_writing()

    assert database.applied_migrations() == []
