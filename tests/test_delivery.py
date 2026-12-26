"""What the Owner is owed on Slack and on Telegram (`qbot.surfaces.delivery`, ADR-0008): one rule
for both, so each test runs on both, through the app; and what the upgrade to it carries over."""

import sqlite3
from collections.abc import Callable, Iterator
from datetime import timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any, Protocol

import pytest
from fastapi import FastAPI

import support.approval_area
from qbot.db import Database
from qbot.gateway.tools import discover_tools
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from qbot.telegram import store as telegram
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.deciding import approve_waiting
from support.fake_slack import dm
from support.fake_telegram import OWNER
from support.proposing_model import proposing
from support.waiting import task_at, until
from test_slack import SlackApp
from test_telegram import Phone

PROPOSED = "Message: "


class There(Protocol):
    """One Surface with its Owner on it."""

    name: str
    client: Any
    clock: FakeClock

    def ask(self, text: str) -> None: ...
    def down(self, down: bool) -> None: ...
    def refuse(self, words: str | None) -> None: ...
    def words(self) -> list[str]: ...
    def buttons(self) -> list[str]: ...
    def tick(self) -> None: ...


class OnSlack:
    name = "Slack"

    def __init__(self, app: SlackApp) -> None:
        self.app, self.client, self.clock = app, app.client, app.clock
        app.claim()

    def ask(self, text: str) -> None:
        self.app.send(dm(text, "5.0"))

    def down(self, down: bool) -> None:
        self.app.slack.refuse = "timeout" if down else None

    def refuse(self, words: str | None) -> None:
        self.app.slack.refuse_words = words

    def words(self) -> list[str]:
        return self.app.slack.words()

    def buttons(self) -> list[str]:
        return [b["text"]["text"] for m in self.app.slack.messages for b in m.buttons()]

    def tick(self) -> None:
        portal = self.client.portal
        assert portal is not None
        portal.call(self.app.surface.deliver)


class OnTelegram:
    name = "Telegram"

    def __init__(self, phone: Phone) -> None:
        self.phone, self.client, self.clock = phone, phone.client, phone.clock

    def ask(self, text: str) -> None:
        self.phone.telegram.message(OWNER, text)

    def down(self, down: bool) -> None:
        self.phone.telegram.set_down(down)

    def refuse(self, words: str | None) -> None:
        self.phone.telegram.refuse_words(words)

    def words(self) -> list[str]:
        return self.phone.to_owner()

    def buttons(self) -> list[str]:
        found = self.phone.telegram.messages(OWNER["id"])
        return [b["text"] for m in found for row in m.buttons or [] for b in row]

    def tick(self) -> None:
        self.phone.sweep()


@pytest.fixture(params=["slack", "telegram"])
def there(
    request: pytest.FixtureRequest, settings: Settings, authenticator: SoftAuthenticator
) -> Iterator[There]:
    """The app whose agent proposes a message to Dana, then answers from the decision."""
    SENT.clear()
    if request.param == "telegram":
        phone = Phone(settings, authenticator, proposing())
        yield OnTelegram(phone)
        phone.close()
    else:
        clock = FakeClock()
        with local_client(
            settings,
            clock=clock,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing()),
            gateway_tools=discover_tools(support.approval_area),
        ) as client:
            register_owner(client, authenticator)
            app = SlackApp(client, clock)
            yield OnSlack(app)
            client.portal.call(app.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]
    SENT.clear()


def _saying(there: There, starting: str) -> list[str]:
    return [words for words in there.words() if words.startswith(starting)]


def _comes(there: There, starting: str) -> str:
    return until(lambda: _saying(there, starting), repr(starting), seen=there.words)[0]


def _decide(there: There, verb: str = "approve") -> str:
    """Decides the one waiting Proposal on the web; returns its Task's id."""
    [proposal] = [
        p for p in there.client.get("/api/inbox").json()["proposals"] if p["status"] == "waiting"
    ]
    response = there.client.post(f"/api/inbox/{proposal['id']}/{verb}")
    assert response.status_code == 200, response.text
    return proposal["taskId"]


def _asked_while(there: There, broken: Callable[[], None]) -> str:
    """Asks for something that waits for the Owner, `broken` once qbot has said it works on it.
    Returns the Task's id, once it waits."""
    broken()
    there.ask("Tell Dana I'm late")
    [task] = until(lambda: there.client.get("/api/tasks").json())
    return task_at(there.client, task["id"], "waiting")["id"]


def test_a_proposal_that_couldnt_be_sent_comes_a_minute_later(there: There) -> None:
    _asked_while(there, lambda: there.down(True))
    there.tick()
    there.down(False)

    # Not at once, however often the timer ticks.
    there.tick()
    assert not _saying(there, PROPOSED)

    there.clock.advance(timedelta(minutes=1))
    there.tick()
    _comes(there, PROPOSED)
    assert there.buttons() == ["Approve", "Reject"]
    there.tick()
    assert len(_saying(there, PROPOSED)) == 1


def test_a_proposal_it_refuses_is_said_to_be_in_the_inbox(there: There) -> None:
    _asked_while(there, lambda: there.refuse(PROPOSED))

    _comes(there, f"Waiting for your approval in qbot's Inbox: {there.name} didn't take")

    there.refuse(None)
    there.clock.advance(timedelta(minutes=5))
    there.tick()
    assert not _saying(there, PROPOSED)
    assert there.buttons() == []


def test_an_answer_that_couldnt_be_sent_comes_once_it_gets_through(there: There) -> None:
    _asked_while(there, lambda: None)
    _comes(there, PROPOSED)
    there.down(True)
    task_at(there.client, _decide(there), "done")
    there.tick()

    # Still out of reach a minute later, and the one after.
    for _ in range(2):
        there.clock.advance(timedelta(minutes=1))
        there.tick()
    there.down(False)
    for _ in range(2):  # The change of the Proposal's message goes first.
        there.clock.advance(timedelta(minutes=1))
        there.tick()
    _comes(there, "Approved: ")
    there.tick()
    assert len(_saying(there, "Approved: ")) == 1


def test_an_answer_it_refuses_is_said_to_be_in_qbots_chat(there: There) -> None:
    _asked_while(there, lambda: None)
    _comes(there, PROPOSED)
    there.refuse("Approved: ")
    task_at(there.client, _decide(there), "done")
    there.tick()

    told = until(lambda: [w for w in there.words() if "in qbot's own chat" in w], seen=there.words)
    assert told == [f"Done in 0s. {there.name} didn't take the answer: it's in qbot's own chat."]


def test_a_decision_made_elsewhere_changes_the_message_once_it_gets_through(there: There) -> None:
    if there.name == "Slack":
        pytest.skip("The fake Slack takes every edit.")
    _asked_while(there, lambda: None)
    _comes(there, PROPOSED)
    there.down(True)
    _decide(there, "reject")
    there.tick()
    assert there.buttons() == ["Approve", "Reject"]

    there.down(False)
    for _ in range(3):
        there.clock.advance(timedelta(minutes=1))
        there.tick()
    until(lambda: there.buttons() == [], "the buttons to go", seen=there.words)


class TestTelegramsOneChat:
    @pytest.fixture
    def phone(self, settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Phone]:
        opened = Phone(settings, authenticator, proposing())
        yield opened
        opened.close()
        SENT.clear()

    def test_a_proposal_asked_for_on_the_web_comes_too(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "todos")  # The Owner has written to the bot.
        until(lambda: phone.to_owner())
        asked = phone.client.post("/api/tasks", json={"text": "Tell Dana I'm late"}).json()
        task_at(phone.client, asked["id"], "waiting")

        phone.sweep()

        assert phone.last().text.startswith(PROPOSED)

    def test_a_run_qbot_couldnt_send_for_hours_still_comes(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "schedule every day at 10:00 tell Dana I'm late")
        until(lambda: len(phone.to_owner()) == 2)
        approve_waiting(phone.client)
        # The run starts, and Telegram isn't there to take it.
        telegram = phone.app.state.telegram
        bot, telegram._bot = telegram._bot, None
        phone.clock.advance(timedelta(days=1))
        _tick(phone)
        [run] = until(lambda: phone.client.get("/api/tasks").json())
        task_at(phone.client, run["id"], "waiting")
        phone.clock.advance(timedelta(hours=5))
        telegram._bot = bot

        phone.sweep()

        assert phone.to_owner()[2].startswith("Running schedule #1: tell Dana I'm late")
        assert phone.last().text.startswith(PROPOSED)

    def test_nothing_goes_to_a_chat_that_isnt_the_owners_any_more(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "Tell Dana I'm late")
        until(lambda: phone.last().buttons if phone.to_owner() else None)
        before = phone.telegram.messages(OWNER["id"])

        phone.app.state.telegram._owner = OWNER["id"] + 1  # Paired again, by another account.
        [proposal] = phone.client.get("/api/inbox").json()["proposals"]
        phone.client.post(f"/api/inbox/{proposal['id']}/approve")
        task_at(phone.client, proposal["taskId"], "done")
        phone.sweep()

        assert phone.telegram.texts(OWNER["id"])[1:] == [m.text for m in before[1:]]


def _tick(phone: Phone) -> None:
    app = phone.client.app
    assert isinstance(app, FastAPI)
    portal = phone.client.portal
    assert portal is not None
    portal.call(app.state.timer.tick)


# --- The upgrade ---

THE_MOVE = "0029_one_delivery.sql"


def _add_migrations(folder: Path, wanted: Callable[[str], bool]) -> None:
    for source in files("qbot").joinpath("migrations").iterdir():
        if source.name.endswith(".sql") and wanted(source.name):
            (folder / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")


@pytest.fixture
def before(tmp_path: Path) -> tuple[Database, Path]:
    """A database as it was before Telegram's rows moved, and its folder of migrations."""
    folder = tmp_path / "migrations"
    folder.mkdir()
    _add_migrations(folder, lambda name: name < THE_MOVE)
    database = Database(tmp_path / "qbot.db", migrations=folder)
    database.migrate()
    return database, folder


def _upgrade(database: Database, folder: Path) -> None:
    """Every migration since, as an install that skipped some versions runs them."""
    _add_migrations(folder, lambda name: name >= THE_MOVE)
    assert database.migrate()[0] == THE_MOVE


def _insert(db: sqlite3.Connection, table: str, **values: Any) -> None:
    """A row, with a filler in every column that needs one."""
    for column in db.execute(f"PRAGMA table_info({table})"):
        needed = column["notnull"] and column["dflt_value"] is None and not column["pk"]
        if needed and column["name"] not in values:
            values[column["name"]] = 0 if column["type"] == "INTEGER" else ""
    names = ", ".join(values)
    marks = ", ".join("?" * len(values))
    db.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(values.values()))  # noqa: S608


def test_the_upgrade_carries_over_what_telegram_sent(before: tuple[Database, Path]) -> None:
    database, folder = before
    at, later = "2026-12-20T08:00:00+00:00", "2026-12-20T08:01:00+00:00"
    with database.connect() as db:
        for task, status in (("old", "done"), ("open", "working"), ("missed", "done")):
            _insert(db, "tasks", id=task, status=status)
        _insert(db, "tasks", id="running", status="working")
        _insert(
            db,
            "telegram_tasks",
            task_id="old",
            chat_id=42,
            kind="asked",
            status_message=7,
            asked_at=at,
            answered_at=later,
        )
        _insert(
            db,
            "telegram_tasks",
            task_id="open",
            chat_id=42,
            kind="draft",
            status_message=8,
            asked_at=at,
        )
        _insert(db, "telegram_messages", chat_id=42, message_id=6, task_id="old")
        _insert(
            db,
            "schedules",
            number=1,
            thread="telegram:42",
            status="active",
            rule="{}",
            made_in="chat",
        )
        _insert(db, "schedule_runs", task_id="missed", schedule=1, at=at)
        _insert(db, "schedule_runs", task_id="running", schedule=1, at=at)
        _insert(db, "app_proposals", id="p-wait", status="waiting", created_at=at)
        _insert(db, "app_proposals", id="p-done", status="approved", created_at=at)
        _insert(db, "app_proposals", id="p-lost", status="waiting", created_at=at)
        for ref, message, settled in (("p-wait", 9, 0), ("p-done", 10, 1), ("p-lost", None, 0)):
            _insert(
                db,
                "telegram_posts",
                kind="proposal",
                ref=ref,
                chat_id=42,
                message_id=message,
                settled=settled,
            )

    _upgrade(database, folder)

    with database.read() as db:
        tasks = {
            row["task_id"]: (row["place"], row["kind"], row["answered"], row["answered_at"])
            for row in db.execute("SELECT * FROM surface_tasks WHERE surface = 'telegram'")
        }
        assert tasks == {
            "old": ("42", "asked", 1, later),
            "open": ("42", "draft", 0, None),
            # Too old for Telegram when it ended, so it was never sent, and isn't now.
            "missed": ("42", "schedule", 1, None),
        }  # "running" is still to be sent: it isn't here yet.
        status = db.execute("SELECT task_id, message_id FROM telegram_status").fetchall()
        assert [tuple(row) for row in status] == [("open", 8)]
        shown = {
            row["ref"]: (row["message"], row["shown"])
            for row in db.execute("SELECT * FROM surface_messages WHERE surface = 'telegram'")
        }
        assert shown == {
            "p-wait": ("9", "waiting"),
            "p-done": ("10", "approved"),
            "p-lost": ("", "waiting"),
        }
        # The old tables are gone (qbot#154); a reply to an earlier message still finds its Task.
        old = "SELECT name FROM sqlite_master WHERE name IN ('telegram_tasks', 'telegram_posts')"
        assert db.execute(old).fetchall() == []
        assert telegram.task_of_message(db, 42, 6) == "old"
