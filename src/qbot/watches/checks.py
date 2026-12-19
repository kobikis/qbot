"""A watch's check: the app reads its source with no model and reports everything it finds now,
or why it couldn't look (ported from software-factory's watch-checks.ts and the Gmail/Calendar
answer mapping of mcp-google-reads.ts, #225/#262). The service keeps what each watch has seen,
so only new items fire.

- A mail watch runs its Gmail query as the Owner wrote it, through the Owner's Gmail MCP
  connection's `search_threads` (On and reviewed: `McpConnections.read_on`).
- A GitHub watch looks through the unread notifications (the notifications token, `qbot.github`)
  for its reason, on its repo or any.
- A Calendar watch looks for its words in the titles of events in the next 60 days, through the
  Calendar connection's `list_events`.

What a source answers is someone else's text: every string kept is cut short, and Google's answer
is read field by field, tolerating any field missing (its exact shape isn't pinned down). One
watch that can't look never stops the others.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from qbot.github import reads as github_reads
from qbot.github.client import GitHubProblem, NotConnected
from qbot.mcp.client import CallResult, McpFailure
from qbot.watches.rules import (
    ITEMS_PER_CHECK,
    Calendar,
    GitHub,
    Item,
    Mail,
    Source,
    cut_text,
    item_text,
    one_line,
)

log = logging.getLogger("qbot.watches")

GMAIL_HOST = "gmailmcp.googleapis.com"
GMAIL_SEARCH_TOOL = "search_threads"
CALENDAR_HOST = "calendarmcp.googleapis.com"
CALENDAR_LIST_TOOL = "list_events"
CALENDAR_AHEAD = timedelta(days=60)
REASON_LIMIT = 300
FIELD_LIMIT = 500

GMAIL_NOT_CONNECTED = (
    "Gmail isn't connected: a Gmail connection with search_threads On is needed "
    "(Settings → Connections)."
)
CALENDAR_NOT_CONNECTED = (
    "Google Calendar isn't connected: a Calendar connection with list_events On is needed "
    "(Settings → Connections)."
)
GITHUB_NOT_CONNECTED = (
    "GitHub notifications aren't connected: add a notifications token in Settings → GitHub."
)
CHECK_FAILED = "The check failed: see qbot's log."


class SourceFailed(Exception):
    """Why a source couldn't be read, in the Owner's words."""


@dataclass(frozen=True)
class Notification:
    item: Item
    reason: str
    """GitHub's own reason code (`review_requested`)."""
    repo: str


class Sources(Protocol):
    """Where checks read, each raising `SourceFailed` with the Owner's words."""

    async def mail(self, query: str) -> list[Item]: ...
    async def events(self, start: datetime, end: datetime) -> list[Item]: ...
    async def notifications(self) -> list[Notification]: ...


@dataclass(frozen=True)
class Found:
    items: list[Item]


@dataclass(frozen=True)
class Failed:
    reason: str


type Outcome = Found | Failed


def _reason(text: str) -> str:
    return cut_text(one_line(text), REASON_LIMIT) or "The check failed."


def _once[T](read: Callable[[], Awaitable[T]]) -> Callable[[], Awaitable[T]]:
    """A read made once for every watch that needs it, failing as one."""
    made: list[T] = []
    failed: list[BaseException] = []

    async def once() -> T:
        if failed:
            raise failed[0]
        if not made:
            try:
                made.append(await read())
            except Exception as error:
                failed.append(error)
                raise
        return made[0]

    return once


async def check(sources: Sources, watches: list[Source], at: datetime) -> list[Outcome]:
    """What each watch's source holds now (at most 50 items each), or why it couldn't look; in
    the order of `watches`."""
    unread = _once(sources.notifications)
    events = _once(lambda: sources.events(at, at + CALENDAR_AHEAD))
    outcomes: list[Outcome] = []
    for source in watches:
        try:
            match source:
                case Mail(query):
                    found = await sources.mail(query)
                case GitHub(reason, repo):
                    found = [
                        n.item
                        for n in await unread()
                        if n.reason == reason and (repo is None or n.repo.lower() == repo.lower())
                    ]
                case Calendar(words):
                    found = [e for e in await events() if words.lower() in e.title.lower()]
            outcomes.append(Found(found[:ITEMS_PER_CHECK]))
        except SourceFailed as failed:
            outcomes.append(Failed(_reason(str(failed))))
        except Exception:
            log.exception("A watch's check failed")
            outcomes.append(Failed(CHECK_FAILED))
    return outcomes


class AppSources:
    """The real sources: MCP connections (`app.state.mcp`) and GitHub (`app.state.github`)."""

    def __init__(self, state: Any) -> None:
        self._state = state

    async def _read_on(
        self, host: str, tool: str, arguments: dict[str, Any], not_connected: str
    ) -> CallResult:
        mcp = getattr(self._state, "mcp", None)
        if mcp is None:
            raise SourceFailed(not_connected)
        try:
            result = await mcp.read_on(host, tool, arguments)
        except McpFailure as failure:
            raise SourceFailed(failure.words) from None
        if result is None:
            raise SourceFailed(not_connected)
        if result.is_error:
            raise SourceFailed(f"The server answered {tool} with an error: {result.text}")
        return result

    async def mail(self, query: str) -> list[Item]:
        arguments = {"query": query, "pageSize": ITEMS_PER_CHECK}
        result = await self._read_on(GMAIL_HOST, GMAIL_SEARCH_TOOL, arguments, GMAIL_NOT_CONNECTED)
        return mail_items(result)

    async def events(self, start: datetime, end: datetime) -> list[Item]:
        arguments = {
            "calendarId": "primary",
            "startTime": _iso(start),
            "endTime": _iso(end),
            "orderBy": "startTime",
        }
        result = await self._read_on(
            CALENDAR_HOST, CALENDAR_LIST_TOOL, arguments, CALENDAR_NOT_CONNECTED
        )
        return event_items(result, start, end)

    async def notifications(self) -> list[Notification]:
        github = getattr(self._state, "github", None)
        if github is None:
            raise SourceFailed(GITHUB_NOT_CONNECTED)
        try:
            threads = await github_reads.unread_threads(github)
        except NotConnected as refused:
            words = str(refused)
            raise SourceFailed(
                GITHUB_NOT_CONNECTED if "aren't connected" in words else words
            ) from None
        except GitHubProblem as problem:
            raise SourceFailed(str(problem)) from None
        return [
            Notification(
                item=Item(
                    id=_text(t.get("id")) or "",
                    title=item_text(_text(t.get("title")) or ""),
                    sender=item_text(_text(t.get("repo")) or ""),
                    link=_text(t.get("link")),
                ),
                reason=_text(t.get("reasonCode")) or "",
                repo=_text(t.get("repo")) or "",
            )
            for t in threads
            if _text(t.get("id"))
        ]


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# --- Google's answers, read field by field ---

type Json = dict[str, Any]


def _obj(value: Any) -> Json | None:
    return value if isinstance(value, dict) else None  # pyright: ignore[reportUnknownVariableType]


def _text(value: Any) -> str | None:
    return value[:FIELD_LIMIT] if isinstance(value, str) else None


def _answer_json(result: CallResult) -> Any:
    """What a tool answered: its structured content, else its text read as JSON."""
    if result.structured is not None:
        return result.structured
    try:
        return json.loads(result.text)
    except ValueError:
        return None


def _list_in(answer: Any, keys: tuple[str, ...], empty_keys: tuple[str, ...]) -> list[Any] | None:
    """The list in an answer: the answer itself, or the first of `keys` that holds one. An answer
    with no list is empty only when it holds nothing but fields Google sends beside the list;
    any other shape is no answer it knows (None), never "nothing there"."""
    if isinstance(answer, list):
        return answer  # pyright: ignore[reportUnknownVariableType]
    found = _obj(answer)
    if found is None:
        return None
    for key in keys:
        if isinstance(found.get(key), list):
            return found[key]
    return [] if all(key in empty_keys for key in found) else None


_GMAIL_EMPTY = ("nextPageToken", "resultSizeEstimate")
_CALENDAR_EMPTY = (
    "kind",
    "etag",
    "summary",
    "description",
    "updated",
    "timeZone",
    "accessRole",
    "defaultReminders",
    "nextPageToken",
    "nextSyncToken",
)


def _header(message: Json, name: str) -> str | None:
    payload = _obj(message.get("payload"))
    headers = (payload or message).get("headers")
    if not isinstance(headers, list):
        return None
    for header in headers:  # pyright: ignore[reportUnknownVariableType]
        found = _obj(header)
        if found is not None and str(found.get("name", "")).lower() == name:
            return _text(found.get("value"))
    return None


def _arrived(message: Json) -> float | None:
    """When a message arrived, in ms: Gmail's `internalDate`, or a date it can read."""
    internal = message.get("internalDate")
    if isinstance(internal, int) or (isinstance(internal, str) and internal.isdigit()):
        return float(internal)
    for value in (message.get("date"), message.get("receivedAt"), _header(message, "date")):
        if isinstance(value, str) and len(value) <= 100:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000
            except ValueError:
                continue
    return None


def mail_items(result: CallResult) -> list[Item]:
    """search_threads' answer as items, one per thread, in Google's order (newest first): the
    thread's newest message by its id (so a new message in a thread is news again), sender and
    subject. A thread listed without its messages goes by its id and newest date."""
    threads = _list_in(_answer_json(result), ("threads", "items", "messages"), _GMAIL_EMPTY)
    if threads is None:
        raise SourceFailed(
            "Google's Gmail server answered search_threads with something that isn't a list of "
            "threads."
        )
    found: list[Item] = []
    for value in threads:
        thread = _obj(value)
        if thread is None:
            continue
        messages: list[Any] = thread.get("messages") or []
        listed = [m for m in (_obj(v) for v in messages) if m is not None]
        newest = max(listed or [thread], key=lambda m: _arrived(m) or 0)
        thread_id = _text(thread.get("id")) or _text(newest.get("threadId"))
        thread_arrived = _arrived(thread)
        by_thread = (
            thread_id
            if thread_id is None or thread_arrived is None
            else f"{thread_id}@{int(thread_arrived)}"
        )
        item_id = (_text(newest.get("id")) if listed else None) or by_thread
        if not item_id:
            continue
        sender = _text(newest.get("sender")) or _text(newest.get("from")) or _header(newest, "from")
        subject = (
            _text(newest.get("subject"))
            or _header(newest, "subject")
            or _text(thread.get("subject"))
        )
        found.append(
            Item(id=item_id, title=item_text(subject or ""), sender=item_text(sender or ""))
        )
    return found


def _event_time(value: Any) -> datetime | None:
    if isinstance(value, str):
        text = value
    elif (found := _obj(value)) is not None:
        date_time, date = found.get("dateTime"), found.get("date")
        if isinstance(date_time, str):
            text = date_time
        elif isinstance(date, str):
            text = f"{date}T00:00:00+00:00"
        else:
            return None
    else:
        return None
    if len(text) > 40:
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def event_items(result: CallResult, start: datetime, end: datetime) -> list[Item]:
    """list_events' answer as items that start in [start, end), soonest first; a cancelled one
    isn't one."""
    events = _list_in(_answer_json(result), ("events", "items"), _CALENDAR_EMPTY)
    if events is None:
        raise SourceFailed(
            "Google's Calendar server answered list_events with something that isn't a list of "
            "events."
        )
    found: list[tuple[datetime, Item]] = []
    for value in events:
        event = _obj(value)
        if event is None or event.get("status") == "cancelled":
            continue
        event_id = _text(event.get("id"))
        at = _event_time(event.get("start"))
        if not event_id or at is None or not start <= at < end:
            continue
        title = _text(event.get("summary")) or _text(event.get("title")) or "(no title)"
        found.append((at, Item(id=event_id, title=item_text(title), start=_iso(at))))
    return [item for _, item in sorted(found, key=lambda pair: pair[0])]
