"""Several writers share the one SQLite file: requests (in worker threads), the gateway's checkpoint
saves and the Tasks (on the event loop), later the timer. None of them may fail with "database is
locked" while another holds the write lock for a moment.

The trap these pin down: a lock wait on the event loop's thread freezes the loop, and the writer it
waits for may need that loop to let go (a request's `DbDep` transaction is committed by FastAPI
through the loop), so both sit out the busy timeout and one fails.
"""

import asyncio
import inspect
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

import qbot.db as db_module
from qbot.agent.protocol import GATEWAY_URL
from qbot.db import BlockingOnTheEventLoop, Database
from qbot.deps import get_db
from qbot.gateway import TOOL_FAILED, TOOL_FAILED_LINE, Gateway
from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolRegistry, ToolResult
from qbot.settings import Settings
from qbot.tasks import ended
from support.agents import LinesRunner
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import make_gateway, open_task

HOLD = 0.3


@contextmanager
def _writer_needing_the_loop(
    database: Database, schedule: Callable[[Callable[[], None]], None]
) -> Generator[threading.Thread]:
    """Another writer holds the write lock, and lets go only once the event loop has run a
    callback `HOLD` seconds from now (`schedule` puts one on it): as a request does whose
    transaction FastAPI commits through the loop."""
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with database.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS lock_probe (n INTEGER)")
            db.execute("INSERT INTO lock_probe VALUES (1)")
            held.set()
            release.wait(10)

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(5)
    schedule(release.set)
    try:
        yield holder
    finally:
        release.set()
        holder.join()


@pytest.mark.anyio
async def test_a_checkpoint_save_waits_for_another_writer_without_freezing_the_app(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    gateway: Gateway = make_gateway(settings, secret_store)
    grant = open_task(gateway)
    loop = asyncio.get_running_loop()
    transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 40000))
    body = {
        "checkpoint_ns": "",
        "checkpoint_id": "c1",
        "type": "json",
        "checkpoint": "e30=",
        "metadata_type": "json",
        "metadata": "e30=",
    }
    started = time.monotonic()

    def schedule(release: Callable[[], None]) -> None:
        loop.call_later(HOLD, release)

    with _writer_needing_the_loop(gateway.database, schedule):
        async with httpx.AsyncClient(transport=transport, base_url=GATEWAY_URL) as agent:
            response = await agent.post(
                "/checkpoints/put", json=body, headers={"authorization": f"Bearer {grant.key}"}
            )

    assert response.status_code == 200, response.text
    assert time.monotonic() - started < 3


def test_a_task_starts_while_another_writer_holds_the_database(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    runner = LinesRunner([json.dumps({"type": "answer", "text": "Here."})])
    with local_client(settings, agent_runner=lambda _: runner) as client:
        register_owner(client, authenticator)
        app = client.app
        assert isinstance(app, FastAPI)
        portal = client.portal
        assert portal is not None

        def schedule(release: Callable[[], None]) -> None:
            async def later() -> None:
                await asyncio.sleep(HOLD)
                release()

            portal.start_task_soon(later)

        with _writer_needing_the_loop(app.state.database, schedule):
            response = client.post("/api/tasks", json={"text": "Still there?"})

        assert response.status_code == 201, response.text
        task_id = response.json()["id"]
        deadline = time.monotonic() + 5
        while client.get(f"/api/tasks/{task_id}").json()["status"] != "done":
            assert time.monotonic() < deadline
            time.sleep(0.01)


def test_a_transaction_that_reads_then_writes_never_finds_the_database_locked(
    settings: Settings,
) -> None:
    """A transaction takes the write lock when it begins, so another writer waits for it rather
    than committing under its feet (which makes SQLite refuse its write at once, busy timeout or
    not)."""
    database = Database(settings.db_path)
    database.migrate()
    with database.connect() as db:
        db.execute("CREATE TABLE counter (n INTEGER)")
        db.execute("INSERT INTO counter VALUES (0)")
    other_done = threading.Event()

    def other_writer() -> None:
        with database.connect() as db:
            db.execute("UPDATE counter SET n = n + 10")
        other_done.set()

    with database.connect() as db:
        (n,) = db.execute("SELECT n FROM counter").fetchone()
        other = threading.Thread(target=other_writer)
        other.start()
        time.sleep(0.1)
        db.execute("UPDATE counter SET n = ?", (n + 1,))
    other.join()

    with database.connect() as db:
        assert db.execute("SELECT n FROM counter").fetchone()[0] == 11
    assert other_done.is_set()


def _uses_db(dependant: Dependant) -> bool:
    return any(d.call is get_db or _uses_db(d) for d in dependant.dependencies)


def test_no_async_route_holds_a_request_transaction(client: TestClient) -> None:
    """`DbDep` holds the write lock until the route returns. An `async def` route runs on the
    event loop, where Tasks and the gateway also write: it would make them wait on it, so it uses
    the service's own (`await database.transaction()`) instead."""
    app: Any = client.app
    offenders: list[str] = []
    for route in iter_route_contexts(app.routes):
        endpoint = route.endpoint
        if endpoint is None or not (
            inspect.iscoroutinefunction(endpoint) or inspect.isasyncgenfunction(endpoint)
        ):
            continue
        dependant = getattr(route, "dependant", None)
        if isinstance(dependant, Dependant) and _uses_db(dependant):
            offenders.append(f"{route.methods} {route.path}")
    assert offenders == []


@pytest.mark.anyio
async def test_a_blocking_write_on_the_event_loop_is_refused_at_once(settings: Settings) -> None:
    """So an area that slips fails its tests, instead of deadlocking now and then in production."""
    database = Database(settings.db_path)
    database.migrate()

    with pytest.raises(BlockingOnTheEventLoop), database.connect():
        pass
    async with database.transaction() as db:
        db.execute("CREATE TABLE ok (n INTEGER)")
    with database.read() as db:
        assert db.execute("SELECT COUNT(*) FROM ok").fetchone()[0] == 0


class _Nothing(ToolInput):
    pass


def _writes_elsewhere(database: Database) -> None:
    with database.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS elsewhere (n INTEGER)")
        db.execute("INSERT INTO elsewhere VALUES (1)")


async def _call_tool(gateway: Gateway, name: str) -> httpx.Response:
    grant = open_task(gateway)
    transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 40000))
    async with httpx.AsyncClient(transport=transport, base_url=GATEWAY_URL) as agent:
        return await agent.post(
            "/tools/call",
            json={"name": name, "arguments": {}},
            headers={"authorization": f"Bearer {grant.key}"},
        )


@pytest.mark.anyio
async def test_an_async_tool_holds_no_write_lock_while_it_awaits(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    """It may await something slow (an MCP server, say): every other writer would wait on it."""
    database: list[Database] = []

    async def awaits_a_writer(ctx: ToolContext, _: _Nothing) -> ToolResult:
        await asyncio.to_thread(_writes_elsewhere, database[0])  # Another writer, meanwhile.
        with pytest.raises(sqlite3.OperationalError):  # Its snapshot is read-only.
            ctx.db.execute("INSERT INTO elsewhere VALUES (2)")
        assert ctx.database is not None
        async with ctx.database.transaction() as db:  # A short write of its own.
            db.execute("INSERT INTO elsewhere VALUES (3)")
        return ToolResult(text="ok")

    tool = GatewayTool(
        name="slow_tool",
        description="Awaits.",
        step="Waiting",
        input=_Nothing,
        run=awaits_a_writer,
        max_calls_per_task=1,
    )
    gateway = make_gateway(settings, secret_store, tools=ToolRegistry([tool]))
    database.append(gateway.database)
    started = time.monotonic()

    response = await _call_tool(gateway, "slow_tool")

    assert response.status_code == 200, response.text
    assert time.monotonic() - started < 3
    with gateway.database.read() as db:
        assert [n for (n,) in db.execute("SELECT n FROM elsewhere ORDER BY n")] == [1, 3]


@pytest.mark.anyio
async def test_a_sync_tool_runs_off_the_event_loop_in_its_own_transaction(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    ran_on: list[threading.Thread] = []

    def writes(ctx: ToolContext, _: _Nothing) -> ToolResult:
        ran_on.append(threading.current_thread())
        ctx.db.execute("CREATE TABLE IF NOT EXISTS mine (n INTEGER)")
        ctx.db.execute("INSERT INTO mine VALUES (1)")
        return ToolResult(text="ok")

    tool = GatewayTool(
        name="sync_tool",
        description="Writes.",
        step="Writing",
        input=_Nothing,
        run=writes,
        max_calls_per_task=1,
    )
    gateway = make_gateway(settings, secret_store, tools=ToolRegistry([tool]))

    response = await _call_tool(gateway, "sync_tool")

    assert response.status_code == 200, response.text
    assert ran_on != [threading.current_thread()]
    with gateway.database.read() as db:
        assert db.execute("SELECT COUNT(*) FROM mine").fetchone()[0] == 1


@pytest.mark.anyio
async def test_many_writers_waiting_at_once_never_starve_the_one_holding_the_lock(
    settings: Settings,
) -> None:
    """More writers wait than the event loop has worker threads (a small CI machine has few):
    the one holding the lock still commits, so they all get their turn, none "locked"."""
    database = Database(settings.db_path)
    database.migrate()
    # Twice the worker threads asyncio's default executor has (`asyncio.to_thread`).
    waiters = min(32, (os.cpu_count() or 1) + 4) * 2

    async def write(n: int) -> None:
        async with database.transaction() as db:
            db.execute("INSERT INTO secrets (name, updated_at) VALUES (?, 'x')", (f"s{n}",))

    started = time.monotonic()
    async with database.transaction() as db:
        jobs = [asyncio.create_task(write(n)) for n in range(waiters)]
        await asyncio.sleep(0.3)  # Every worker thread is now waiting for the lock.
        db.execute("INSERT INTO secrets (name, updated_at) VALUES ('first', 'x')")
    await asyncio.gather(*jobs)

    assert time.monotonic() - started < 4
    with database.read() as db:
        assert db.execute("SELECT COUNT(*) FROM secrets").fetchone()[0] == waiters + 1


def test_a_long_hold_of_the_write_lock_is_logged_with_who_held_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(db_module, "SLOW_LOCK_SECONDS", 0.05)
    database = Database(settings.db_path)
    database.migrate()

    def other_writer() -> None:
        with database.connect() as other:
            other.execute("INSERT INTO secrets (name, updated_at) VALUES ('b', 'x')")

    other = threading.Thread(target=other_writer)
    with caplog.at_level(logging.WARNING, logger="qbot.db"), database.connect() as db:
        db.execute("INSERT INTO secrets (name, updated_at) VALUES ('a', 'x')")
        other.start()
        time.sleep(0.2)
    other.join(5)

    words = caplog.text
    assert "test_db_locking.py" in words
    assert (
        "test_a_long_hold_of_the_write_lock_is_logged_with_who_held_it held the write lock for"
        in words
    )
    assert "other_writer waited" in words


@pytest.mark.anyio
async def test_a_tool_whose_write_fails_says_so_under_the_answer_and_in_the_log(
    settings: Settings, secret_store: MemorySecretStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A write that fails (the database stayed locked, say) is rolled back: the Owner is told,
    the model is told, and the log has why. Never a silent loss."""

    def fails(ctx: ToolContext, _: _Nothing) -> ToolResult:
        ctx.db.execute("CREATE TABLE IF NOT EXISTS mine (n INTEGER)")
        ctx.db.execute("INSERT INTO mine VALUES (1)")
        raise sqlite3.OperationalError("database is locked")

    tool = GatewayTool(
        name="failing_tool",
        description="Fails.",
        step="Failing",
        input=_Nothing,
        run=fails,
        max_calls_per_task=1,
    )
    gateway = make_gateway(settings, secret_store, tools=ToolRegistry([tool]))
    grant = open_task(gateway)
    transport = httpx.ASGITransport(
        app=gateway.app, client=("127.0.0.1", 40000), raise_app_exceptions=False
    )

    with caplog.at_level(logging.ERROR):
        async with httpx.AsyncClient(transport=transport, base_url=GATEWAY_URL) as agent:
            response = await agent.post(
                "/tools/call",
                json={"name": "failing_tool", "arguments": {}},
                headers={"authorization": f"Bearer {grant.key}"},
            )

    assert response.status_code == 500
    assert response.json()["detail"] == TOOL_FAILED.format(tool="failing_tool")
    assert grant.answer_lines == [TOOL_FAILED_LINE.format(tool="failing_tool")]
    assert "database is locked" in caplog.text
    with gateway.database.read() as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'mine'").fetchone() is None


def test_a_task_is_seen_ended_only_once_what_areas_do_at_its_end_is_written(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Surface delivers when it sees a Task end (its answer, then a Skill offer an area made
    at its end): what areas write then is there already, or the Surface would miss it, however
    long another writer keeps the lock just then."""

    def hook(db: sqlite3.Connection, now: Any, task_id: str, status: str) -> None:
        db.execute("INSERT INTO secrets (name, updated_at) VALUES (?, 'x')", (f"end-{task_id}",))

    def failing_hook(db: sqlite3.Connection, now: Any, task_id: str, status: str) -> None:
        db.execute("INSERT INTO secrets (name, updated_at) VALUES ('half-done', 'x')")
        raise RuntimeError("an area's bug")

    monkeypatch.setattr(ended, "_hooks", lambda: [failing_hook, hook])
    runner = LinesRunner([json.dumps({"type": "answer", "text": "Here."})])
    with local_client(settings, agent_runner=lambda _: runner) as client:
        register_owner(client, authenticator)
        app: Any = client.app
        database: Database = app.state.database
        tasks = app.state.tasks
        notify = tasks._notify
        others: list[threading.Thread] = []

        def another_writer(got: threading.Event) -> None:
            with database.connect():
                got.set()
                time.sleep(0.4)

        def notify_then_someone_writes(task_id: str) -> None:
            notify(task_id)
            with database.read() as db:
                status = db.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if status is not None and status[0] != "working" and not others:
                got = threading.Event()
                others.append(threading.Thread(target=another_writer, args=(got,)))
                others[0].start()
                got.wait(5)

        tasks._notify = notify_then_someone_writes
        task_id = client.post("/api/tasks", json={"text": "Hi"}).json()["id"]
        deadline = time.monotonic() + 10
        while client.get(f"/api/tasks/{task_id}").json()["status"] == "working":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        with database.read() as db:
            names = {row[0] for row in db.execute("SELECT name FROM secrets")}
        others[0].join(5)

    assert f"end-{task_id}" in names
    assert "half-done" not in names  # A failing hook leaves nothing, and the others still run.
