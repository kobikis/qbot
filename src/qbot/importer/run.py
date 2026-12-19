"""The import itself: each thing software-factory's Assistant kept, written into qbot's database
one at a time, each in its own short write transaction with its `imported` row, so a running
qbot is never kept waiting long and an interrupted import picks up where it stopped.

A dry run is the same import, run on a copy of qbot's database in a scratch folder that is thrown
away after: what it counts is what a real run would do, and nothing of qbot's changes.
"""

import json
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from qbot.db import Database
from qbot.deps import timestamp
from qbot.facts import store as facts
from qbot.importer.sources import (
    Fields,
    Sources,
    Unreadable,
    checkpoint,
    jsonl,
    number,
    objects,
    section,
    text,
)
from qbot.lists import store as lists
from qbot.lists.items import EntryItem, ListItem, ListRefused, PlainItem
from qbot.mcp import store as mcp
from qbot.mcp.definitions import (
    SWITCHES,
    Definition,
    checked,
    connection_name_problem,
)
from qbot.mcp.net import url_problem
from qbot.memory import store as memory
from qbot.notes import store as notes
from qbot.notes.files import TYPES, AttachmentFiles, plain_name, problem
from qbot.schedules import service as schedules
from qbot.schedules.rules import ScheduleError, check_rule, check_skip_check
from qbot.schedules.tracked import TrackedPoint, TrackedRefused, TrackedSeries
from qbot.schedules.tracked import check_name as tracked_name
from qbot.schedules.tracked import check_unit as tracked_unit
from qbot.skills import library
from qbot.todos import store as todos
from qbot.watches import service as watches
from qbot.watches.rules import (
    INSTRUCTION_LIMIT,
    NAME_LIMIT,
    QUERY_LIMIT,
    WORDS_LIMIT,
    Ask,
    Calendar,
    GitHub,
    Mail,
    ParsedWatch,
    Source,
    Tell,
    Then,
    WatchRefused,
)

type Clock = Callable[[], datetime]
type Kind = Literal[
    "notes", "lists", "facts", "memory", "todos", "schedules", "watches", "mcp", "skills"
]

KINDS: tuple[Kind, ...] = (
    "notes",
    "lists",
    "facts",
    "memory",
    "todos",
    "schedules",
    "watches",
    "mcp",
    "skills",
)
LABELS: dict[Kind, str] = {
    "notes": "Notes",
    "lists": "Lists",
    "facts": "Facts",
    "memory": "Memory",
    "todos": "To-dos",
    "schedules": "Schedules",
    "watches": "Watches",
    "mcp": "MCP connections",
    "skills": "Skills",
}

SURFACES: dict[str, Literal["web", "slack", "telegram"]] = {
    "ui": "web",
    "slack": "slack",
    "telegram": "telegram",
}


@dataclass
class Tally:
    """One kind's count: written now, in qbot already (imported before, or the same thing was
    there), and left out."""

    new: int = 0
    already: int = 0
    left_out: int = 0


@dataclass
class Report:
    dry_run: bool
    sources: Sources
    tallies: dict[Kind, Tally] = field(default_factory=lambda: {kind: Tally() for kind in KINDS})
    notes: list[str] = field(default_factory=list[str])
    """What was left out or changed on the way, one line each, in the Owner's words."""

    def counts(self) -> dict[str, tuple[int, int, int]]:
        return {kind: (t.new, t.already, t.left_out) for kind, t in self.tallies.items()}

    def lines(self) -> list[str]:
        """The report the command prints."""
        heading = (
            "Dry run of the import from software-factory: nothing was written. "
            "A real run does this:"
            if self.dry_run
            else "Imported from software-factory:"
        )
        width = max(len(label) for label in LABELS.values())
        rows = [
            f"  {LABELS[kind]:<{width}}  {t.new} new · {t.already} already in qbot · "
            f"{t.left_out} left out"
            for kind, t in self.tallies.items()
        ]
        out = [
            heading,
            *rows,
            "",
            "Read from (read-only):",
            f"  Assistant data:   {self.sources.assistant}",
            f"  Checkpoint:       {self.sources.checkpoint}",
            f"  Assistant skills: {self.sources.skills}",
        ]
        if self.notes:
            out += ["", "Left out or changed:", *(f"  - {note}" for note in self.notes)]
        out += [
            "",
            "Imported Schedules and Watches are paused: resume them on their pages once "
            "software-factory's are paused. They answer in qbot's chat.",
            "No secret was imported: paste the MCP tokens (or sign in), GitHub, Slack and "
            "Telegram again in qbot's Settings.",
        ]
        return out


class _LeftOut(Exception):
    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class _Already(Exception):
    pass


def _quoted(words: str, limit: int = 50) -> str:
    line = " ".join(words.split()) or "(no words)"
    return f"“{line if len(line) <= limit else line[: limit - 1] + '…'}”"


def _time(value: Any) -> str | None:
    """A software-factory time (`toISOString()`) as qbot stores times, or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp(moment) if moment.tzinfo is not None else None


def _day(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


class _Import:
    def __init__(self, sources: Sources, data_dir: Path, clock: Clock, report: Report) -> None:
        self.sources = sources
        self.data_dir = data_dir
        self.database = Database(data_dir / "qbot.db")
        self.files = AttachmentFiles(data_dir)
        self.clock = clock
        self.report = report
        # An Attachment's bytes, read before its Note's transaction, by its new id.
        self._bytes: dict[str, bytes] = {}

    def note(self, line: str) -> None:
        self.report.notes.append(line)

    def one(
        self,
        kind: Kind,
        source_id: str,
        what: str,
        write: Callable[[sqlite3.Connection], str],
        undo: Callable[[], None] = lambda: None,
    ) -> None:
        """Writes one thing with its `imported` row in one transaction, unless an earlier run
        did. `write` returns what it became in qbot; it raises `_Already` when qbot has it,
        `_LeftOut` when it can't come."""
        tally = self.report.tallies[kind]
        try:
            with self.database.connect() as db:
                if db.execute(
                    "SELECT 1 FROM imported WHERE kind = ? AND source_id = ?", (kind, source_id)
                ).fetchone():
                    raise _Already
                target = write(db)
                db.execute(
                    "INSERT INTO imported (kind, source_id, target, imported_at) "
                    "VALUES (?, ?, ?, ?)",
                    (kind, source_id, target, timestamp(self.clock())),
                )
        except _Already:
            undo()
            tally.already += 1
            return
        except _LeftOut as left:
            undo()
            tally.left_out += 1
            self.note(f"{what}: {left.why}")
            return
        except BaseException:
            undo()
            raise
        tally.new += 1

    def left_out(self, kind: Kind, what: str, why: str) -> None:
        self.report.tallies[kind].left_out += 1
        self.note(f"{what}: {why}")

    def unreadable_lines(self, kind: Kind, path: Path, count: int) -> None:
        if count:
            self.report.tallies[kind].left_out += count
            self.note(f"{path}: {count} line{'s' if count != 1 else ''} qbot can't read.")

    # --- The Assistant's data folder ---

    def notes_and_lists(self) -> None:
        path = self.sources.assistant / "notes" / "notes.jsonl"
        found = jsonl(path)
        self.unreadable_lines("notes", path, found.unreadable)
        for entry in found.entries:
            note_id, title = text(entry, "id"), text(entry, "title")
            if not note_id or title is None:
                self.left_out("notes", "A Note in notes.jsonl", "it has no id or title.")
                continue
            if isinstance(entry.get("items"), list):
                self._list(note_id, title, entry)
            else:
                self._note(note_id, title, entry)

    def _note(self, note_id: str, title: str, entry: Fields) -> None:
        what = f"Note {_quoted(title)}"
        at = _time(entry.get("createdAt")) or timestamp(self.clock())
        attachments: list[notes.Attachment] = []
        for given in objects(entry.get("attachments")):
            attachment = self._attachment(what, given)
            if attachment is not None:
                attachments.append(attachment)
        written: list[str] = []

        def write(db: sqlite3.Connection) -> str:
            for attachment in attachments:
                self.files.write(attachment.id, self._bytes[attachment.id])
                written.append(attachment.id)
            try:
                made = notes.import_note(
                    db,
                    title=title,
                    text=text(entry, "body") or "",
                    created_at=at,
                    updated_at=_time(entry.get("updatedAt")) or at,
                    attachments=attachments,
                )
            except notes.NoteError as refused:
                raise _LeftOut(refused.words) from None
            return made.id

        def undo() -> None:
            for attachment_id in written:
                self.files.remove(attachment_id)

        self.one("notes", note_id, what, write, undo)
        for attachment in attachments:
            self._bytes.pop(attachment.id, None)

    def _attachment(self, what: str, given: Fields) -> notes.Attachment | None:
        """An Attachment of a Note with its file read, or None (and why) when it can't come."""
        source_id, name, mime_type = text(given, "id"), text(given, "name"), text(given, "mimeType")
        shown = name or "an attachment"
        if not source_id or not name or mime_type is None:
            self.note(f"{what}: {shown} isn't one qbot can read, so the Note comes without it.")
            return None
        path = self.sources.assistant / "notes" / "files" / source_id
        if "/" in source_id or source_id.startswith("."):
            self.note(f"{what}: {shown} isn't one qbot can read, so the Note comes without it.")
            return None
        try:
            data = path.read_bytes()
        except OSError:
            self.note(
                f"{what}: the file of {shown} isn't in software-factory's folder, so the Note "
                "comes without it."
            )
            return None
        name = plain_name(name)
        refusal = problem(name, mime_type, data)
        if refusal is not None:
            self.note(f"{what}: {refusal} The Note comes without it.")
            return None
        attachment_id = _new_id()
        self._bytes[attachment_id] = data
        return notes.Attachment(
            id=attachment_id,
            name=name,
            kind=TYPES[mime_type],
            mime_type=mime_type,
            size=len(data),
            caption=(text(given, "caption") or "")[: notes.MAX_CAPTION],
        )

    def _list(self, note_id: str, title: str, entry: Fields) -> None:
        what = f"List {_quoted(title)}"
        items: list[ListItem] = []
        for given in objects(entry.get("items")):
            by: Literal["owner", "agent"] = "agent" if given.get("by") == "assistant" else "owner"
            item_text, key, value = text(given, "text"), text(given, "key"), text(given, "value")
            if item_text is not None:
                items.append(PlainItem(_new_id(), item_text, given.get("done") is True, by))
            elif key is not None and value is not None:
                items.append(EntryItem(_new_id(), key, value, by))
        at = _time(entry.get("createdAt")) or timestamp(self.clock())

        def write(db: sqlite3.Connection) -> str:
            try:
                made = lists.import_list(
                    db,
                    self.clock(),
                    title,
                    items,
                    created_at=at,
                    updated_at=_time(entry.get("updatedAt")) or at,
                )
            except ListRefused as refused:
                if refused.status == 409:
                    raise _Already from None
                raise _LeftOut(refused.words) from None
            return made.id

        self.one("lists", note_id, what, write)

    def facts(self) -> None:
        path = self.sources.assistant / "facts" / "facts.jsonl"
        found = jsonl(path)
        self.unreadable_lines("facts", path, found.unreadable)
        for entry in found.entries:
            fact_id, words = text(entry, "id"), text(entry, "text")
            if not fact_id or not words:
                self.left_out("facts", "A Fact in facts.jsonl", "it has no id or words.")
                continue

            def write(db: sqlite3.Connection, words: str = words) -> str:
                if facts.number_of(facts.listing(db), words) is not None:
                    raise _Already
                try:
                    return facts.add(db, self.clock(), words).id
                except facts.FactRefused as refused:
                    raise _LeftOut(str(refused)) from None

            self.one("facts", fact_id, f"Fact {_quoted(words)}", write)

    def memory(self) -> None:
        path = self.sources.assistant / "memory" / "tasks.jsonl"
        found = jsonl(path)
        self.unreadable_lines("memory", path, found.unreadable)
        for entry in found.entries:
            task_id, request, at = (
                text(entry, "taskId"),
                text(entry, "text"),
                _time(entry.get("at")),
            )
            if not task_id or request is None or at is None:
                self.left_out(
                    "memory", "A memory in tasks.jsonl", "it has no Task id, words or time."
                )
                continue
            names = [
                n for n in cast(list[Any], entry.get("attachments") or []) if isinstance(n, str)
            ]

            def write(
                db: sqlite3.Connection,
                task_id: str = task_id,
                request: str = request,
                at: str = at,
                entry: Fields = entry,
                names: list[str] = names,
            ) -> str:
                if not memory.remember_imported(
                    db,
                    task_id=task_id,
                    at=at,
                    request=request,
                    answer=text(entry, "result"),
                    failure=text(entry, "failure"),
                    external=entry.get("external") is True,
                    attachments=names,
                ):
                    raise _Already
                return task_id

            self.one("memory", task_id, f"Memory {_quoted(request)}", write)

    # --- The checkpoint ---

    def todos(self, saved: Fields | None) -> None:
        for entry in section(saved, "todos", "todos"):
            todo_id, words = text(entry, "id"), text(entry, "text") or ""
            what = f"To-do {_quoted(words)}"
            if not todo_id:
                self.left_out("todos", what, "it has no id.")
                continue

            def write(db: sqlite3.Connection, entry: Fields = entry, words: str = words) -> str:
                qbots = entry.get("source") == "assistant"
                done = entry.get("status") == "Done"
                created = _time(entry.get("createdAt")) or timestamp(self.clock())
                try:
                    made = todos.import_todo(
                        db,
                        self.clock(),
                        text=words,
                        due=_day(entry.get("due")),
                        source="qbot" if qbots else "owner",
                        surface=None if qbots else SURFACES.get(str(entry.get("from")), "web"),
                        done=done,
                        created_at=created,
                        snoozed_until=_day(entry.get("snoozedUntil")),
                        done_at=_time(entry.get("doneAt")) or (created if done else None),
                    )
                except todos.AlreadyListed:
                    raise _Already from None
                except todos.TodoRefused as refused:
                    raise _LeftOut(str(refused)) from None
                return made.id

            self.one("todos", todo_id, what, write)

    def schedules(self, saved: Fields | None) -> None:
        for entry in section(saved, "schedules", "schedules"):
            schedule_id, words = text(entry, "id"), text(entry, "text") or ""
            what = f"Schedule #{entry.get('number', '?')} {_quoted(words)}"
            status = entry.get("status")
            if not schedule_id:
                self.left_out("schedules", what, "it has no id.")
                continue
            if status == "Waiting":
                self.left_out(
                    "schedules", what, "it still waits for your approval in software-factory."
                )
                continue
            if status not in ("Active", "Paused"):
                self.left_out("schedules", what, "it was a one-off, and it has run.")
                continue
            try:
                rule = check_rule(entry.get("rule"))
                skip_if = check_skip_check(entry.get("skipIf"))
                zone = text(entry, "timeZone") or ""
                ZoneInfo(zone)
            except (ScheduleError, ZoneInfoNotFoundError, ValueError) as refused:
                self.left_out("schedules", what, str(refused) or "its time zone isn't known.")
                continue
            tracked = self._tracked(what, entry.get("tracked"))

            def write(
                db: sqlite3.Connection,
                entry: Fields = entry,
                words: str = words,
                rule: Any = rule,
                skip_if: Any = skip_if,
                zone: str = zone,
                tracked: list[TrackedSeries] = tracked,
            ) -> str:
                try:
                    made = schedules.import_paused(
                        db,
                        text=words,
                        rule=rule,
                        time_zone=zone,
                        skip_if=skip_if,
                        created_at=_time(entry.get("createdAt")) or timestamp(self.clock()),
                        last_run=_last_run(entry.get("lastRun")),
                        tracked=tracked,
                    )
                except ScheduleError as refused:
                    raise _LeftOut(str(refused)) from None
                return str(made.number)

            self.one("schedules", schedule_id, what, write)

    def _tracked(self, what: str, value: Any) -> list[TrackedSeries]:
        kept: dict[str, TrackedSeries] = {}
        for given in objects(value):
            try:
                name = tracked_name(text(given, "name") or "")
                unit = tracked_unit(text(given, "unit") or "")
            except TrackedRefused as refused:
                self.note(f"{what}: a tracked value is left out: {refused}")
                continue
            points: dict[str, TrackedPoint] = {}
            for point in objects(given.get("points")):
                day, amount = _day(point.get("date")), number(point, "value")
                if day is not None and amount is not None:
                    points[day] = TrackedPoint(day, amount)
            if name not in kept:
                kept[name] = TrackedSeries(name, unit, tuple(points[d] for d in sorted(points)))
        return list(kept.values())

    def watches(self, saved: Fields | None) -> None:
        for entry in section(saved, "watches", "watches"):
            watch_id, name = text(entry, "id"), text(entry, "name") or ""
            what = f"Watch #{entry.get('number', '?')} {_quoted(name)}"
            if not watch_id:
                self.left_out("watches", what, "it has no id.")
                continue
            if entry.get("status") == "Waiting":
                self.left_out(
                    "watches", what, "it still waits for your approval in software-factory."
                )
                continue
            parsed = _watch(name, entry.get("source"), entry.get("then"))
            if parsed is None:
                self.left_out("watches", what, "qbot can't read what it watches or does.")
                continue

            def write(
                db: sqlite3.Connection, entry: Fields = entry, parsed: ParsedWatch = parsed
            ) -> str:
                try:
                    made = watches.import_paused(
                        db,
                        parsed,
                        made_in=SURFACES.get(str(entry.get("from")), "web"),
                        created_at=_time(entry.get("createdAt")) or timestamp(self.clock()),
                    )
                except WatchRefused as refused:
                    raise _LeftOut(str(refused)) from None
                return str(made.number)

            self.one("watches", watch_id, what, write)

    def mcp(self, saved: Fields | None) -> None:
        for entry in section(saved, "mcpConnections", "connections"):
            name, url = text(entry, "name") or "", text(entry, "url") or ""
            what = f"MCP connection {_quoted(name)}"
            sign_in = entry.get("signIn")
            refusal = connection_name_problem(name) or url_problem(url)
            if refusal is None and sign_in not in ("none", "header-token", "oauth"):
                refusal = "qbot doesn't know how it signs in."
            if refusal is not None:
                self.left_out("mcp", what, refusal)
                continue
            tools = self._mcp_tools(what, entry)
            oauth: Any = entry.get("oauth")
            header = text(entry, "header") if sign_in == "header-token" else None

            def write(
                db: sqlite3.Connection,
                name: str = name,
                url: str = url,
                sign_in: Any = sign_in,
                header: str | None = header,
                entry: Fields = entry,
                oauth: Any = oauth,
                tools: list[mcp.ImportedTool] = tools,
            ) -> str:
                if mcp.find(db, name) is not None:
                    raise _Already
                mcp.import_connection(
                    db,
                    name=name,
                    server_id=_new_id()[:16],
                    url=url,
                    sign_in=sign_in,
                    header=header or None,
                    may_receive_reads=entry.get("mayReceiveReads") is True,
                    oauth_issuer=text(cast(Fields, oauth), "issuer")
                    if isinstance(oauth, dict)
                    else None,
                    tools=tools,
                    now=timestamp(self.clock()),
                )
                return name

            self.one("mcp", name, what, write)

    def _mcp_tools(self, what: str, entry: Fields) -> list[mcp.ImportedTool]:
        """The connection's tools with the Owner's switches and the definitions they reviewed.
        A connection switched off as a whole has every tool Off (qbot has no whole-connection
        switch)."""
        listed_value: Any = entry.get("listed")
        listed: dict[str, Definition] = {}
        if isinstance(listed_value, dict):
            for given in objects(cast(Fields, listed_value).get("tools")):
                definition = checked(given)
                if definition is not None:
                    listed[definition.name] = definition
        enabled = entry.get("enabled") is not False
        if not enabled:
            self.note(f"{what}: it was switched off in software-factory, so its tools are Off.")
        tools: list[mcp.ImportedTool] = []
        seen: set[str] = set()
        for given in objects(entry.get("tools")):
            name = text(given, "name")
            if name is None or name in seen:
                continue
            seen.add(name)
            switch = given.get("switch")
            pinned = checked(given.get("pinned"))
            shown = listed.get(name) or pinned or checked(given.get("seen"))
            if switch not in SWITCHES or shown is None:
                continue
            switch = switch if enabled else "off"
            # An Off tool's switch is what matters; there's nothing it could do unreviewed.
            tools.append(
                mcp.ImportedTool(
                    name, switch, shown, pinned or (shown if switch == "off" else None)
                )
            )
        order = list(listed)
        return sorted(tools, key=lambda t: order.index(t.name) if t.name in order else len(order))

    # --- The Brain's Assistant skills ---

    def skills(self) -> None:
        folder = self.sources.skills
        if not folder.is_dir():
            return
        for manifest_path in sorted(folder.glob("*.json")):
            name = manifest_path.stem
            what = f"Skill {name}"
            try:
                manifest: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
            except OSError, ValueError:
                self.left_out("skills", what, "its manifest can't be read.")
                continue
            files = _skill_files(folder / name)
            if not isinstance(manifest, dict) or files is None:
                self.left_out("skills", what, "its folder isn't there, or a file in it isn't text.")
                continue
            enabled = cast(Fields, manifest).get("enabled") is True

            def write(
                db: sqlite3.Connection,
                files: list[library.SkillFile] = files,
                enabled: bool = enabled,
            ) -> str:
                entry = next((f for f in files if f.path == library.ENTRY), None)
                named = library.front_matter(entry.text).get("name") if entry else None
                if named and db.execute("SELECT 1 FROM skills WHERE name = ?", (named,)).fetchone():
                    raise _Already
                try:
                    review = library.check_files(db, files).review
                except library.SkillRefused as refused:
                    raise _LeftOut(str(refused)) from None
                added = library.add(
                    db,
                    library.library_root(self.data_dir),
                    files=files,
                    now=timestamp(self.clock()),
                    origin="upload",
                    reviewed=review.version,
                    enabled=enabled,
                )
                return added.name

            self.one("skills", name, what, write)

    def run(self) -> None:
        self.database.migrate()
        if not self.sources.assistant.is_dir():
            self.note(f"{self.sources.assistant} isn't there: no Notes, Lists, Facts or Memory.")
        self.notes_and_lists()
        self.facts()
        self.memory()
        try:
            saved = checkpoint(self.sources.checkpoint)
        except Unreadable as unreadable:
            saved = None
            self.note(f"{unreadable} No to-dos, Schedules, Watches or MCP connections.")
        else:
            if saved is None:
                self.note(
                    f"{self.sources.checkpoint} isn't there: no to-dos, Schedules, Watches or "
                    "MCP connections."
                )
        self.todos(saved)
        self.schedules(saved)
        self.watches(saved)
        self.mcp(saved)
        if not self.sources.skills.is_dir():
            self.note(f"{self.sources.skills} isn't there: no Skills.")
        self.skills()


def _new_id() -> str:
    return uuid.uuid4().hex


def _last_run(value: Any) -> dict[str, Any] | None:
    """A Schedule's last run as qbot keeps it, without software-factory's Task."""
    if not isinstance(value, dict):
        return None
    fields = cast(Fields, value)
    at = _time(fields.get("at"))
    outcome = fields.get("outcome")
    if at is None or outcome not in ("Ran", "Skipped"):
        return None
    if outcome == "Skipped":
        return {"at": at, "outcome": "skipped", "reason": text(fields, "reason")}
    return {"at": at, "outcome": "ran", "late": fields.get("late") is True}


def _watch(name: str, source: Any, then: Any) -> ParsedWatch | None:
    if not 0 < len(name) <= NAME_LIMIT or not isinstance(source, dict):
        return None
    given = cast(Fields, source)
    found: Source
    match given.get("kind"):
        case "mail":
            query = text(given, "query") or ""
            if not 0 < len(query) <= QUERY_LIMIT:
                return None
            found = Mail(query)
        case "github":
            reason, repo = text(given, "reason"), text(given, "repo")
            if not reason:
                return None
            found = GitHub(reason, repo or None)
        case "calendar":
            words = text(given, "words") or ""
            if not 0 < len(words) <= WORDS_LIMIT:
                return None
            found = Calendar(words)
        case _:
            return None
    action: Then
    if isinstance(then, dict) and cast(Fields, then).get("kind") == "ask":
        instruction = text(cast(Fields, then), "instruction") or ""
        if not 0 < len(instruction) <= INSTRUCTION_LIMIT:
            return None
        action = Ask(instruction)
    elif isinstance(then, dict) and cast(Fields, then).get("kind") == "tell":
        action = Tell()
    else:
        return None
    return ParsedWatch(name, found, action)


def _skill_files(folder: Path) -> list[library.SkillFile] | None:
    """A Skill's files, paths relative to its folder; None if one isn't UTF-8 text. Dot-files
    and dot-folders are never read: the library wouldn't keep them, and they are where a stray
    secret would be."""
    if not folder.is_dir():
        return None
    files: list[library.SkillFile] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(folder).as_posix()
        if any(part.startswith(".") for part in relative.split("/")):
            continue
        try:
            files.append(library.SkillFile(relative, path.read_text(encoding="utf-8")))
        except OSError, UnicodeDecodeError:
            return None
    return files


def run_import(sources: Sources, data_dir: Path, *, clock: Clock, dry_run: bool = False) -> Report:
    """Imports software-factory's Assistant data into the qbot whose data folder is `data_dir`,
    or, with `dry_run`, works out what that would do on a throwaway copy."""
    report = Report(dry_run=dry_run, sources=sources)
    if not dry_run:
        _Import(sources, data_dir, clock, report).run()
        return report
    scratch = Path(tempfile.mkdtemp(prefix="qbot-import-dry-run-"))
    try:
        real = data_dir / "qbot.db"
        if real.exists():
            source = sqlite3.connect(real)
            target = sqlite3.connect(scratch / "qbot.db")
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
        _Import(sources, scratch, clock, report).run()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return report
