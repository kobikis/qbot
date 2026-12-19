"""Import from software-factory (qbot#22): run once at cutover, it reads software-factory's
Assistant data read-only (from fixture copies here, never the Owner's real folders) and writes it
into qbot's database. Secrets never cross, nothing is imported twice, a dry run writes nothing
and says what a real run would do, and imported Schedules and Watches start paused."""

import io
import json
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.importer import Sources, run_import
from qbot.importer.__main__ import main
from qbot.mcp.service import McpNetwork
from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_mcp import FakeMcp
from support.fakes import MemorySecretStore

FIXTURE = Path(__file__).parent / "fixtures" / "software-factory"
PLANTED = b"sf-planted-secret-7d1f3c9e"
PASSPORT_PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"passport pixels"


@pytest.fixture
def sources(tmp_path: Path) -> Sources:
    """A copy of software-factory's folders, as the import finds them."""
    copy = tmp_path / "software-factory"
    shutil.copytree(FIXTURE, copy)
    return Sources(
        assistant=copy / "assistant",
        checkpoint=copy / "state" / "foreman.json",
        skills=copy / "brain" / "skills" / "assistant",
    )


@contextmanager
def signed_in(
    settings: Settings,
    clock: FakeClock,
    *,
    mcp: FakeMcp | None = None,
    secrets: MemorySecretStore | None = None,
) -> Generator[TestClient]:
    """qbot started after the import, with the Owner signed in."""
    with local_client(
        settings,
        clock=clock,
        secret_store=secrets,
        mcp_network=McpNetwork(transport=httpx.ASGITransport(mcp or FakeMcp())),
    ) as client:
        register_owner(client, SoftAuthenticator(settings.origin))
        yield client


def by(key: str, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row[key]): row for row in rows}


def test_notes_come_with_their_attachments_and_dates(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        notes = by("title", owner.get("/api/notes").json()["notes"])
        passport = notes["Passport"]
        assert passport["text"] == "Number in the **photo**; renew by 2029."
        assert passport["createdAt"] == "2026-11-02T08:15:30+00:00"
        assert passport["updatedAt"] == "2026-11-03T10:00:00+00:00"
        [photo] = passport["attachments"]
        assert photo["name"] == "passport.png"
        assert photo["caption"] == "Photo page"
        got = owner.get(f"/api/notes/{passport['id']}/attachments/{photo['id']}")
        assert got.content == PASSPORT_PNG
        assert notes["Wi-Fi at the cabin"]["text"] == "Network: cabin-5g"
        # The file of the receipt's photo isn't in software-factory's folder: the Note comes
        # without it.
        assert notes["Receipt"]["attachments"] == []
        found = owner.get("/api/notes", params={"search": "photo page"}).json()["notes"]
        assert [note["title"] for note in found] == ["Passport"]


def test_lists_keep_their_items_ticks_and_the_agents_tag(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        found = by("title", owner.get("/api/notes").json()["notes"])
        groceries = found["groceries"]["items"]
        assert [(i["text"], i["done"], i["addedByQbot"]) for i in groceries] == [
            ("milk", False, False),
            ("eggs", True, False),
            ("olive oil", False, True),
        ]
        phones = found["phones"]["items"]
        assert [(i["key"], i["value"]) for i in phones] == [
            ("bub", "0521112233"),
            ("dana", "0547654321"),
        ]
        assert found["groceries"]["createdAt"] == "2026-12-01T09:00:00+00:00"


def test_facts_keep_their_order(settings: Settings, sources: Sources, clock: FakeClock) -> None:
    run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        facts = owner.get("/api/facts").json()["facts"]
        assert [fact["text"] for fact in facts] == [
            "I live in Tel Aviv.",
            "Answer briefly, in English.",
        ]


def test_memory_is_recalled_like_qbots_own(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        entries = by("request", owner.get("/api/memory").json()["entries"])
        passport = entries["When does my passport expire?"]
        assert passport["content"] == "Your passport expires in March 2029."
        assert passport["at"] == "2026-11-04T08:00:00+00:00"
        assert passport["failed"] is False
        mail = entries["Summarise today's mail"]
        assert mail["external"] is True
        assert mail["attachments"] == ["inbox.png"]
        dentist = entries["Book the dentist"]
        assert (dentist["failed"], dentist["content"]) == (True, "The calendar isn't connected.")
        found = owner.get("/api/memory", params={"search": "passport"}).json()["entries"]
        assert [entry["request"] for entry in found] == ["When does my passport expire?"]


def test_todos_come_open_snoozed_or_done_where_they_were_added(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        listing = owner.get("/api/todos").json()
        [bank] = listing["open"]
        assert (bank["text"], bank["due"], bank["source"], bank["surface"]) == (
            "Call the bank",
            "2026-12-22",
            "owner",
            "slack",
        )
        [insurance] = listing["snoozed"]
        assert (insurance["text"], insurance["source"], insurance["snoozedUntil"]) == (
            "Renew the car insurance",
            "qbot",
            "2026-12-28",
        )
        [rent] = listing["done"]
        assert (rent["text"], rent["doneAt"]) == ("Pay rent", "2026-12-18T09:00:00+00:00")


def test_a_checkpoint_saved_with_fakes_in_the_world_imports_the_same(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    # With any fake in software-factory's world (canned agents, the fake tracker…) the Foreman
    # saves `{checkpoint, fakeWorld}` instead of the bare checkpoint. The Owner's real file was
    # like that at cutover, and the import must read it the same way.
    saved: dict[str, Any] = json.loads(sources.checkpoint.read_text())
    sources.checkpoint.write_text(json.dumps({"checkpoint": saved, "fakeWorld": {"tracker": {}}}))

    report = run_import(sources, settings.data_dir, clock=clock)

    assert report.counts() == EVERY_KIND_FIRST_RUN
    assert not any("isn't a version 1 checkpoint" in line for line in report.notes)


def test_a_wrapped_checkpoint_of_another_version_is_still_refused(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    saved: dict[str, Any] = json.loads(sources.checkpoint.read_text())
    saved["version"] = 2
    sources.checkpoint.write_text(json.dumps({"checkpoint": saved, "fakeWorld": {}}))

    report = run_import(sources, settings.data_dir, clock=clock)

    assert report.counts()["todos"] == (0, 0, 0)
    assert any("isn't a version 1 checkpoint" in line for line in report.notes)


def test_schedules_start_paused_with_their_tracked_values(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    report = run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        found = by("text", owner.get("/api/schedules").json()["schedules"])
        # The one waiting for approval and the one-off that ran stay behind.
        assert set(found) == {"Use the morning-digest skill", "Check the GitHub notifications"}
        digest = found["Use the morning-digest skill"]
        assert digest["status"] == "paused"
        assert digest["nextRunAt"] is None
        assert digest["rule"] == {"kind": "daily", "time": "07:00"}
        assert digest["timeZone"] == "Asia/Jerusalem"
        [series] = digest["tracked"]
        assert (series["name"], series["unit"]) == ("TLV–BKK June", "$")
        assert [(p["date"], p["value"]) for p in series["points"]] == [
            ("2026-12-17", 650),
            ("2026-12-18", 612),
        ]
        assert digest["lastResult"].startswith("Ran ")
        github = found["Check the GitHub notifications"]
        assert github["status"] == "paused"
        assert github["skipIf"] == {"kind": "unread-mail", "from": "notifications@github.com"}
        assert github["lastResult"].startswith("Skipped ")
        resumed = owner.post(f"/api/schedules/{digest['number']}/resume")
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "active"
    assert report.counts()["schedules"] == (2, 0, 2)
    assert any("still waits for your approval" in line for line in report.notes)


def test_watches_start_paused(settings: Settings, sources: Sources, clock: FakeClock) -> None:
    report = run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        found = by("name", owner.get("/api/watches").json()["watches"])
        assert set(found) == {"Invoices from Dana", "Reviews on qbot"}
        dana = found["Invoices from Dana"]
        assert (dana["status"], dana["statusText"]) == ("paused", "Paused")
        assert dana["thenText"].endswith("summarise it and tell me the amount")
        assert found["Reviews on qbot"]["madeIn"] == "telegram"
        resumed = owner.post(f"/api/watches/{dana['number']}/resume")
        assert (
            resumed.json()["statusText"] == "Active: its first check records what's already there"
        )
    assert report.counts()["watches"] == (2, 0, 1)


def test_mcp_connections_keep_their_address_and_tool_switches_but_no_secret(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    report = run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        found = by("name", owner.get("/api/mcp").json()["connections"])
        # A connection on the local network can't be one of qbot's.
        assert set(found) == {"gmail", "linear", "notion"}
        gmail = found["gmail"]
        assert (gmail["url"], gmail["signIn"], gmail["status"]) == (
            "https://gmailmcp.googleapis.com/mcp/v1",
            "oauth",
            "not-connected",
        )
        assert gmail["signedIn"] is False
        assert gmail["oauthIssuer"] == "https://accounts.google.com"
        tools = {t["name"]: (t["switch"], t["review"]) for t in gmail["tools"]}
        assert tools == {
            "search_threads": ("on", None),
            "send_message": ("ask", None),
            "delete_thread": ("off", None),
        }
        linear = found["linear"]
        assert (linear["signIn"], linear["header"], linear["mayReceiveReads"]) == (
            "header-token",
            "X-Api-Key",
            True,
        )
        # Switched off as a whole in software-factory: every tool is Off.
        assert [t["switch"] for t in found["notion"]["tools"]] == ["off"]
        # Nothing is offered to the agent until the Owner connects it.
        app = owner.app
        assert isinstance(app, FastAPI)
        assert app.state.mcp.gateway_tools() == []
    assert report.counts()["mcp"] == (3, 0, 1)


def test_an_imported_connection_works_once_its_token_is_pasted(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    saved: dict[str, Any] = json.loads(sources.checkpoint.read_text())
    saved["mcpConnections"]["connections"] = [
        {
            "name": "tasks",
            "url": "https://tasks.mcp.example/mcp",
            "signIn": "header-token",
            "enabled": True,
            "tools": [
                {
                    "name": "create_task",
                    "switch": "on",
                    "pinned": {
                        "name": "create_task",
                        "description": "Creates a task.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"title": {"type": "string"}},
                        },
                    },
                }
            ],
        }
    ]
    sources.checkpoint.write_text(json.dumps(saved))
    run_import(sources, settings.data_dir, clock=clock)
    fake = FakeMcp(auth="token")
    secrets = MemorySecretStore()

    with signed_in(settings, clock, mcp=fake, secrets=secrets) as owner:
        pasted = owner.put("/api/mcp/tasks/secret", json={"token": "fake-header-token"})
        assert pasted.status_code == 200, pasted.text
        assert "fake-header-token" not in pasted.text
        assert secrets.read("mcp-tasks-token") == "fake-header-token"
        tasks = pasted.json()
        assert tasks["status"] == "connected"
        tools = {t["name"]: (t["switch"], t["review"]) for t in tasks["tools"]}
        # The Owner's switch stays; a tool software-factory never had starts at Ask, reviewed.
        assert tools == {"create_task": ("on", None), "search_tasks": ("ask", None)}
        app = owner.app
        assert isinstance(app, FastAPI)
        names = {tool.name for tool in app.state.mcp.gateway_tools()}
        assert names == {"tasks__create_task", "tasks__search_tasks"}


def test_an_imported_oauth_connection_takes_the_owners_own_client(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    run_import(sources, settings.data_dir, clock=clock)
    secrets = MemorySecretStore()

    with signed_in(settings, clock, secrets=secrets) as owner:
        token = owner.put("/api/mcp/gmail/secret", json={"token": "a-token"})
        assert token.status_code == 400
        assert token.json()["detail"] == "Only a header-token connection takes a token."
        pasted = owner.put(
            "/api/mcp/gmail/secret", json={"clientId": "client-1", "clientSecret": "shh-1"}
        )
        assert pasted.status_code == 200, pasted.text
        assert "shh-1" not in pasted.text
        assert json.loads(secrets.read("mcp-gmail-oauth-pasted") or "{}") == {
            "clientId": "client-1",
            "clientSecret": "shh-1",
        }


def test_assistant_skills_come_enabled_or_not_and_never_one_that_runs_code(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    report = run_import(sources, settings.data_dir, clock=clock)

    with signed_in(settings, clock) as owner:
        skills = by("name", owner.get("/api/skills").json()["skills"])
        assert set(skills) == {"morning-digest", "weather-words"}
        digest = skills["morning-digest"]
        assert digest["enabled"] is True
        assert digest["problem"] is None
        assert [f["path"] for f in digest["files"]] == ["SKILL.md", "notes.md"]
        assert skills["weather-words"]["enabled"] is False
    assert report.counts()["skills"] == (2, 0, 1)
    [backup] = [line for line in report.notes if line.startswith("Skill run-backup")]
    assert "runs code" in backup


EVERY_KIND_FIRST_RUN = {
    "notes": (3, 0, 1),  # The line that isn't JSON.
    "lists": (2, 0, 0),
    "facts": (2, 0, 1),  # The one with no id.
    "memory": (3, 0, 0),
    "todos": (3, 0, 1),  # The one with no words.
    "schedules": (2, 0, 2),
    "watches": (2, 0, 1),
    "mcp": (3, 0, 1),
    "skills": (2, 0, 1),
}


def _snapshot(data_dir: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every table's rows, and every file's bytes, under a data folder."""
    import sqlite3

    rows: dict[str, list[tuple[Any, ...]]] = {}
    db = sqlite3.connect(data_dir / "qbot.db")
    try:
        names = [
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if not row[0].startswith(("sqlite_", "schema_migrations")) and "_search" not in row[0]
        ]
        for name in sorted(names):
            rows[name] = sorted(db.execute(f"SELECT * FROM {name}").fetchall(), key=repr)  # noqa: S608
    finally:
        db.close()
    files = sorted(
        (str(path.relative_to(data_dir)), path.read_bytes())
        for path in data_dir.rglob("*")
        if path.is_file() and not path.name.startswith("qbot.db")
    )
    rows["files"] = [tuple(f) for f in files]
    return rows


def test_running_it_again_changes_nothing(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    first = run_import(sources, settings.data_dir, clock=clock)
    assert first.counts() == EVERY_KIND_FIRST_RUN
    before = _snapshot(settings.data_dir)
    clock.now = clock.now.replace(hour=12)

    again = run_import(sources, settings.data_dir, clock=clock)

    assert _snapshot(settings.data_dir) == before
    assert again.counts() == {
        kind: (0, new, left_out) for kind, (new, _, left_out) in EVERY_KIND_FIRST_RUN.items()
    }


def test_the_dry_run_writes_nothing_and_matches_the_real_run(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    with signed_in(settings, clock) as owner:  # qbot has run, and the Owner added a Fact.
        assert owner.post("/api/facts", json={"text": "I live in Tel Aviv."}).status_code == 201
    before = _snapshot(settings.data_dir)

    dry = run_import(sources, settings.data_dir, clock=clock, dry_run=True)

    assert _snapshot(settings.data_dir) == before
    real = run_import(sources, settings.data_dir, clock=clock)
    assert dry.counts() == real.counts()
    assert dry.counts()["facts"] == (1, 1, 1)
    assert dry.notes == real.notes
    assert dry.lines()[1:] == real.lines()[1:]
    assert dry.lines()[0] == (
        "Dry run of the import from software-factory: nothing was written. A real run does this:"
    )
    assert real.lines()[0] == "Imported from software-factory:"


def test_no_secret_is_imported_even_one_left_in_a_source_file(
    settings: Settings, sources: Sources, clock: FakeClock
) -> None:
    # The fixture has a planted token beside an MCP connection, in its credential, in a
    # refresh token, at the checkpoint's top level, in a to-do, a Fact, a Note, a memory line
    # and a Skill's dot-file.
    planted = [
        path
        for path in sources.assistant.parent.rglob("*")
        if path.is_file() and PLANTED in path.read_bytes()
    ]
    assert len(planted) == 5
    secrets = MemorySecretStore()

    run_import(sources, settings.data_dir, clock=clock)
    with signed_in(settings, clock, secrets=secrets):
        pass

    for path in settings.data_dir.rglob("*"):
        if path.is_file():
            assert PLANTED not in path.read_bytes(), path
    assert secrets.values == {}


def test_the_command_prints_what_it_did(
    settings: Settings, sources: Sources, tmp_path: Path
) -> None:
    printed = io.StringIO()
    flags = [
        "--assistant",
        str(sources.assistant),
        "--checkpoint",
        str(sources.checkpoint),
        "--skills",
        str(sources.skills),
    ]

    code = main(["--dry-run", *flags], env={"QBOT_DATA_DIR": str(settings.data_dir)}, out=printed)

    assert code == 0
    lines = printed.getvalue().splitlines()
    assert lines[:10] == [
        "Dry run of the import from software-factory: nothing was written. A real run does this:",
        "  Notes            3 new · 0 already in qbot · 1 left out",
        "  Lists            2 new · 0 already in qbot · 0 left out",
        "  Facts            2 new · 0 already in qbot · 1 left out",
        "  Memory           3 new · 0 already in qbot · 0 left out",
        "  To-dos           3 new · 0 already in qbot · 1 left out",
        "  Schedules        2 new · 0 already in qbot · 2 left out",
        "  Watches          2 new · 0 already in qbot · 1 left out",
        "  MCP connections  3 new · 0 already in qbot · 1 left out",
        "  Skills           2 new · 0 already in qbot · 1 left out",
    ]
    assert f"  Checkpoint:       {sources.checkpoint}" in lines
    assert lines[-1] == f"qbot's data folder: {settings.data_dir}"
    assert not (settings.data_dir / "qbot.db").exists()
