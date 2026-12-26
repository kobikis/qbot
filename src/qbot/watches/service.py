"""The Owner's watches in the app's database (ported from software-factory's watches.ts and
watch-view.ts, #262): made from the Owner's chat words, approved in the Inbox, checked on the
app's timer, paused, resumed and deleted.

- Only the Owner's words make a watch: their chat command, which waits for their approval in the
  Inbox (an app-made Proposal, `inbox_kinds.py`), or qbot's Proposal in those same words
  (`propose_watch`, `gateway_tools.py`, qbot#59), made only once the Owner approves it. Nothing
  else the agent says or reads makes one, and none is checked before it is approved.
- The first check after approving or resuming only records what's already there; after that each
  new item fires once (`watch_seen` keeps the newest 500 a watch).
- A firing is a Task in a Conversation of its own: "tell me" is qbot's notice, written with no
  model; anything else is the Owner's instruction plus the item's id, never its subject or sender.
- At most 20 watches, 10 firings a watch a day (the Owner's day; it says once that it stays quiet
  until tomorrow), and a watch pauses itself after 10 failed checks in a row.

Call these with a write transaction (`qbot.db`); the timer job (`timer_jobs.py`) does the reads
and starts the Tasks.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from qbot.deps import timestamp
from qbot.inbox import store as inbox
from qbot.watches.checks import Failed, Found, Outcome
from qbot.watches.rules import (
    Ask,
    Calendar,
    GitHub,
    Item,
    Mail,
    ParsedWatch,
    Source,
    Tell,
    Then,
    WatchRefused,
    describe_source,
    describe_then,
    fired_text,
    task_text,
    watch_key,
)

MAX_WATCHES = 20
FIRINGS_PER_DAY = 10
FAILURES_TO_PAUSE = 10
CHECK_EVERY = timedelta(minutes=30)
SEEN_KEPT = 500
PAGE = "/watches"

type Status = Literal["waiting", "active", "paused"]
type Surface = Literal["web", "slack", "telegram"]

NO_SUCH_WATCH = "There is no such watch."
WAITS = "That watch waits for your approval in the Inbox."
FULL = f"There are {MAX_WATCHES} watches already. Delete one first."
LIST_END = "`watch pause|resume|delete N` changes one."
NONE_YET = "No watches yet. Make one like `watch github review_requested owner/repo then tell me`."
SURFACE_NAMES = {"web": "qbot's chat", "slack": "Slack", "telegram": "Telegram"}


class NoSuchWatch(LookupError):
    def __init__(self) -> None:
        super().__init__(NO_SUCH_WATCH)


@dataclass(frozen=True)
class Watch:
    number: int
    name: str
    source: Source
    then: Then
    status: Status
    made_in: Surface
    thread: str | None
    created_at: str
    baseline_pending: bool
    next_check_at: str | None
    last_checked_at: str | None
    last_fired: dict[str, Any] | None
    last_error: dict[str, Any] | None
    failures: int
    paused_because: str | None
    fired_day: str | None
    fired_count: int
    throttled: bool


@dataclass(frozen=True)
class Firing:
    """What a check's finding does: a Task for `text`, answered by qbot itself with `answer`
    (a notice) or, with no answer, by the agent. `title` is the item's (untrusted) title, shown
    as the watch's last firing; None for a notice about the watch itself. `key` is the item's
    seen key: it is remembered, and counted against the day's firings, with the firing's Task
    (`fired`), so a firing that never became a Task fires at the next check."""

    text: str
    answer: str | None
    title: str | None
    key: str | None = None


def _source_json(source: Source) -> str:
    match source:
        case Mail(query):
            value: dict[str, Any] = {"kind": "mail", "query": query}
        case GitHub(reason, repo):
            value = {"kind": "github", "reason": reason, "repo": repo}
        case Calendar(words):
            value = {"kind": "calendar", "words": words}
    return json.dumps(value)


def _source(raw: str) -> Source:
    value = json.loads(raw)
    match value["kind"]:
        case "mail":
            return Mail(value["query"])
        case "github":
            return GitHub(value["reason"], value.get("repo"))
        case _:
            return Calendar(value["words"])


def _watch(row: sqlite3.Row) -> Watch:
    instruction = row["instruction"]
    return Watch(
        number=row["number"],
        name=row["name"],
        source=_source(row["source"]),
        then=Tell() if instruction is None else Ask(instruction),
        status=row["status"],
        made_in=row["made_in"],
        thread=row["thread"],
        created_at=row["created_at"],
        baseline_pending=bool(row["baseline_pending"]),
        next_check_at=row["next_check_at"],
        last_checked_at=row["last_checked_at"],
        last_fired=None if row["last_fired"] is None else json.loads(row["last_fired"]),
        last_error=None if row["last_error"] is None else json.loads(row["last_error"]),
        failures=row["failures"],
        paused_because=row["paused_because"],
        fired_day=row["fired_day"],
        fired_count=row["fired_count"],
        throttled=bool(row["throttled"]),
    )


def all_watches(db: sqlite3.Connection) -> list[Watch]:
    """Every watch, in the order they were made."""
    return [_watch(r) for r in db.execute("SELECT * FROM watches ORDER BY number").fetchall()]


def key_of(watch: Watch) -> str:
    return watch_key(watch.source, watch.then)


def same_as(db: sqlite3.Connection, key: str) -> Watch | None:
    """The watch (waiting, active or paused) that is the same as `key` (`watch_key`)."""
    return next((w for w in all_watches(db) if key_of(w) == key), None)


def find(db: sqlite3.Connection, number: int) -> Watch | None:
    row = db.execute("SELECT * FROM watches WHERE number = ?", (number,)).fetchone()
    return None if row is None else _watch(row)


def get(db: sqlite3.Connection, number: int) -> Watch:
    found = find(db, number)
    if found is None:
        raise NoSuchWatch
    return found


# --- The Owner's changes ---


def create(
    db: sqlite3.Connection,
    now: datetime,
    parsed: ParsedWatch,
    *,
    made_in: Surface,
    thread: str | None = None,
    private_thread: str | None = None,
) -> Watch:
    """A watch the Owner asked for in chat: it waits for their approval, in the Inbox and at
    `private_thread` (`ChatCommandContext`). Raises `WatchRefused` when there are 20 already."""
    watch = _insert(db, now, parsed, made_in=made_in, thread=thread)
    number = watch.number
    from qbot.watches.inbox_kinds import WATCH_KIND

    inbox.open_app_proposal(
        db,
        WATCH_KIND,
        ref=str(number),
        title=f"Watch #{number}: {watch.name}",
        detail=proposal_detail(watch),
        see=inbox.SeeAlso(label=f"See watch #{number} on the Watches page", path=PAGE),
        now=timestamp(now),
        thread=private_thread,
    )
    return watch


def create_approved(
    db: sqlite3.Connection,
    now: datetime,
    parsed: ParsedWatch,
    *,
    made_in: Surface,
    thread: str | None = None,
) -> Watch:
    """A watch qbot proposed in the Owner's words (`propose_watch`, qbot#59), which the Owner
    approved in the Inbox: made as the Owner's own is once approved, Active from its next check,
    which only records what's already there. Raises `WatchRefused` when there are 20 already."""
    watch = _insert(db, now, parsed, made_in=made_in, thread=thread)
    _restart(db, watch.number, now)
    return get(db, watch.number)


def _insert(
    db: sqlite3.Connection,
    now: datetime,
    parsed: ParsedWatch,
    *,
    made_in: Surface,
    thread: str | None,
) -> Watch:
    """A new watch, waiting; refused when there are 20 already."""
    (count,) = db.execute("SELECT COUNT(*) FROM watches").fetchone()
    if count >= MAX_WATCHES:
        raise WatchRefused(FULL)
    number = db.execute(
        "INSERT INTO watches (name, source, instruction, status, made_in, thread, created_at) "
        "VALUES (?, ?, ?, 'waiting', ?, ?, ?)",
        (
            parsed.name,
            _source_json(parsed.source),
            parsed.then.instruction if isinstance(parsed.then, Ask) else None,
            made_in,
            thread,
            timestamp(now),
        ),
    ).lastrowid
    return get(db, number or 0)


def import_paused(
    db: sqlite3.Connection, parsed: ParsedWatch, *, made_in: Surface, created_at: str
) -> Watch:
    """A watch brought in from software-factory (qbot#22): approved there, paused here, so the
    two never both check it. Resuming it makes its first check record what's already there.
    Its firings answer in qbot's chat. Raises `WatchRefused` when there are 20 already."""
    (count,) = db.execute("SELECT COUNT(*) FROM watches").fetchone()
    if count >= MAX_WATCHES:
        raise WatchRefused(FULL)
    number = db.execute(
        "INSERT INTO watches (name, source, instruction, status, made_in, created_at) "
        "VALUES (?, ?, ?, 'paused', ?, ?)",
        (
            parsed.name,
            _source_json(parsed.source),
            parsed.then.instruction if isinstance(parsed.then, Ask) else None,
            made_in,
            created_at,
        ),
    ).lastrowid
    return get(db, number or 0)


def proposal_detail(watch: Watch) -> str:
    return "\n".join(
        [
            f"Looks at {describe_source(watch.source)}",
            f"Then: {describe_then(watch.then)}",
            f"Asked for in {SURFACE_NAMES[watch.made_in]}. It's never checked until you approve, "
            "and its first check only records what's already there.",
        ]
    )


def _restart(db: sqlite3.Connection, number: int, now: datetime) -> None:
    """Active, from what's there at its next check, which is due now."""
    db.execute(
        "UPDATE watches SET status = 'active', baseline_pending = 1, failures = 0, "
        "paused_because = NULL, next_check_at = ? WHERE number = ?",
        (timestamp(now), number),
    )


def pause(db: sqlite3.Connection, number: int) -> Watch:
    watch = get(db, number)
    if watch.status == "waiting":
        raise WatchRefused(WAITS)
    db.execute(
        "UPDATE watches SET status = 'paused', next_check_at = NULL WHERE number = ?", (number,)
    )
    return get(db, number)


def resume(db: sqlite3.Connection, now: datetime, number: int) -> Watch:
    """Active again: what came while it was paused doesn't fire."""
    watch = get(db, number)
    if watch.status == "waiting":
        raise WatchRefused(WAITS)
    if watch.status == "paused":
        _restart(db, number, now)
    return get(db, number)


def delete(db: sqlite3.Connection, now: datetime, number: int) -> Watch:
    """Gone, with what it has seen; one still waiting leaves the Inbox."""
    watch = get(db, number)
    inbox.withdraw_app_proposals(db, "watch", str(number), timestamp(now))
    db.execute("DELETE FROM watches WHERE number = ?", (number,))
    return watch


def decided(db: sqlite3.Connection, ref: str, approved: bool, now: str) -> None:
    """The Owner's decision in the Inbox: approve has it checked from the next tick (its first
    check records what's there), reject drops it."""
    watch = find(db, int(ref))
    if watch is None or watch.status != "waiting":
        return
    if approved:
        _restart(db, watch.number, datetime.fromisoformat(now))
    else:
        db.execute("DELETE FROM watches WHERE number = ?", (watch.number,))


# --- Checks ---


def due(db: sqlite3.Connection, now: datetime) -> list[Watch]:
    """The Active watches whose check is due."""
    rows = db.execute(
        "SELECT * FROM watches WHERE status = 'active' AND next_check_at <= ? ORDER BY number",
        (timestamp(now),),
    ).fetchall()
    return [_watch(row) for row in rows]


def seen_key(source: Source, item: Item) -> str:
    """What makes an item new for its watch: its id, and for a calendar event its start and
    title too, so a changed event is news."""
    if isinstance(source, Calendar):
        return f"{item.id}@{item.start or ''}#{item.title}"
    return item.id


def event_when(start: str, zone: str) -> str | None:
    """ "Tue 8 Dec at 11:00": a calendar event's start in the Owner's time zone."""
    try:
        at = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
    except ValueError:
        return None
    return f"{at:%a} {at.day} {at:%b} at {at:%H:%M}"


def notice_text(watch: Watch) -> str:
    """The Task a notice answers: the watch, in the Owner's own words."""
    return f"Watch #{watch.number}: {watch.name}"


def checked(
    db: sqlite3.Connection, number: int, outcome: Outcome, now: datetime, zone: str
) -> list[Firing]:
    """A watch's check, done: records it and says what fires. Nothing, for a watch that is no
    longer Active (paused or deleted meanwhile)."""
    watch = find(db, number)
    if watch is None or watch.status != "active":
        return []
    at = timestamp(now)
    db.execute(
        "UPDATE watches SET next_check_at = ? WHERE number = ?",
        (timestamp(now + CHECK_EVERY), number),
    )
    if isinstance(outcome, Failed):
        return _failed(db, watch, outcome.reason, at)
    return _found(db, watch, outcome, now, zone)


def _failed(db: sqlite3.Connection, watch: Watch, reason: str, at: str) -> list[Firing]:
    failures = watch.failures + 1
    error = json.dumps({"at": at, "reason": reason})
    if failures < FAILURES_TO_PAUSE:
        db.execute(
            "UPDATE watches SET failures = ?, last_error = ? WHERE number = ?",
            (failures, error, watch.number),
        )
        return []
    db.execute(
        "UPDATE watches SET status = 'paused', failures = ?, last_error = ?, paused_because = ?, "
        "baseline_pending = 0, next_check_at = NULL WHERE number = ?",
        (
            failures,
            error,
            f"Its check failed {failures} times in a row: {reason}",
            watch.number,
        ),
    )
    said = (
        f"Watch '{watch.name}' paused itself: its check failed {failures} times in a row "
        f"({reason}). Say `watch resume {watch.number}` once it's fixed."
    )
    return [Firing(text=notice_text(watch), answer=said, title=None)]


def _found(
    db: sqlite3.Connection, watch: Watch, found: Found, now: datetime, zone: str
) -> list[Firing]:
    keys = [seen_key(watch.source, item) for item in found.items]
    db.execute(
        "UPDATE watches SET failures = 0, last_checked_at = ? WHERE number = ?",
        (timestamp(now), watch.number),
    )
    known = {
        row["key"]
        for row in db.execute("SELECT key FROM watch_seen WHERE watch = ?", (watch.number,))
    }
    if watch.baseline_pending:
        _remember(db, watch.number, keys)
        db.execute("UPDATE watches SET baseline_pending = 0 WHERE number = ?", (watch.number,))
        return []
    # Newest first as read, so the oldest new item fires first; each key once.
    fresh: dict[str, Item] = {}
    for key, item in reversed(list(zip(keys, found.items, strict=True))):
        if key not in known and key not in fresh:
            fresh[key] = item
    if not fresh:
        _remember(db, watch.number, keys)
        return []
    today = now.astimezone(ZoneInfo(zone)).date().isoformat()
    count, throttled = (
        (watch.fired_count, watch.throttled) if watch.fired_day == today else (0, False)
    )
    firings: list[Firing] = []
    fires = count
    for key, item in fresh.items():
        if fires >= FIRINGS_PER_DAY:
            if not throttled:
                said = (
                    f"Watch '{watch.name}' fired {FIRINGS_PER_DAY} times today, so it stays "
                    "quiet until tomorrow. `watches` lists it."
                )
                firings.append(Firing(text=notice_text(watch), answer=said, title=None))
                throttled = True
            continue
        fires += 1
        firings.append(_firing(watch, item, key, zone))
    # What fires is remembered with its Task (`fired`); the rest now.
    firing_keys = {f.key for f in firings}
    _remember(db, watch.number, [key for key in keys if key not in firing_keys])
    db.execute(
        "UPDATE watches SET fired_day = ?, fired_count = ?, throttled = ? WHERE number = ?",
        (today, count, int(throttled), watch.number),
    )
    return firings


def _firing(watch: Watch, item: Item, key: str, zone: str) -> Firing:
    if isinstance(watch.then, Ask):
        text = task_text(watch.source, watch.then.instruction, item)
        return Firing(text=text, answer=None, title=item.title, key=key)
    when = event_when(item.start, zone) if item.start is not None else None
    return Firing(
        text=notice_text(watch),
        answer=fired_text(watch.name, item, when),
        title=item.title,
        key=key,
    )


def _remember(db: sqlite3.Connection, number: int, keys: list[str]) -> None:
    """What the check saw becomes the newest seen; the oldest beyond 500 are forgotten."""
    (top,) = db.execute(
        "SELECT COALESCE(MAX(seen_at), 0) FROM watch_seen WHERE watch = ?", (number,)
    ).fetchone()
    for order, key in enumerate(reversed(keys), start=top + 1):
        db.execute(
            "INSERT INTO watch_seen (watch, key, seen_at) VALUES (?, ?, ?) "
            "ON CONFLICT (watch, key) DO UPDATE SET seen_at = excluded.seen_at",
            (number, key, order),
        )
    db.execute(
        "DELETE FROM watch_seen WHERE watch = ? AND key NOT IN (SELECT key FROM watch_seen "
        "WHERE watch = ? ORDER BY seen_at DESC LIMIT ?)",
        (number, number, SEEN_KEPT),
    )


def fired(db: sqlite3.Connection, number: int, task_id: str, firing: Firing, now: datetime) -> None:
    """A firing's Task exists, in the same transaction: it is the watch's, and (for an item) its
    last firing, its item seen and counted against the day's firings."""
    title = firing.title
    db.execute(
        "INSERT OR IGNORE INTO watch_firings (task_id, watch, at) VALUES (?, ?, ?)",
        (task_id, number, timestamp(now)),
    )
    if firing.key is not None:
        _remember(db, number, [firing.key])
        db.execute("UPDATE watches SET fired_count = fired_count + 1 WHERE number = ?", (number,))
    if title is not None:
        last = json.dumps({"at": timestamp(now), "title": title, "taskId": task_id})
        db.execute("UPDATE watches SET last_fired = ? WHERE number = ?", (last, number))


# --- What the Owner sees ---


class LastFired(BaseModel):
    at: str
    title: str
    """The item's title: someone else's words, shown as plain text."""
    taskId: str
    conversationId: str | None


class LastError(BaseModel):
    at: str
    reason: str


class WatchView(BaseModel):
    number: int
    name: str
    status: Status
    statusText: str
    sourceText: str
    thenText: str
    madeIn: Surface
    createdAt: str
    lastCheckedAt: str | None
    lastFired: LastFired | None
    lastError: LastError | None
    failing: bool
    proposalId: str | None
    """The Inbox Proposal that waits for the Owner's approval."""


def status_text(watch: Watch) -> str:
    """Where a watch stands, in words."""
    if watch.status == "waiting":
        return "Waits for your approval in the Inbox"
    if watch.status == "paused":
        return (
            f"Paused itself. {watch.paused_because}"
            if watch.paused_because is not None
            else "Paused"
        )
    if watch.baseline_pending:
        return "Active: its first check records what's already there"
    return "Active"


def view(db: sqlite3.Connection, watch: Watch) -> WatchView:
    last_fired = None
    if watch.last_fired is not None:
        row = db.execute(
            "SELECT conversation_id FROM conversation_tasks WHERE task_id = ?",
            (watch.last_fired["taskId"],),
        ).fetchone()
        last_fired = LastFired(
            **watch.last_fired, conversationId=None if row is None else row["conversation_id"]
        )
    return WatchView(
        number=watch.number,
        name=watch.name,
        status=watch.status,
        statusText=status_text(watch),
        sourceText=describe_source(watch.source),
        thenText=describe_then(watch.then),
        madeIn=watch.made_in,
        createdAt=watch.created_at,
        lastCheckedAt=watch.last_checked_at,
        lastFired=last_fired,
        lastError=None if watch.last_error is None else LastError(**watch.last_error),
        failing=watch.paused_because is not None or watch.failures > 0,
        proposalId=inbox.waiting_app_proposal(db, "watch", str(watch.number)),
    )


def views(db: sqlite3.Connection) -> list[WatchView]:
    return [view(db, watch) for watch in all_watches(db)]


def _line(watch: Watch) -> str:
    error = (
        f" Last error: {watch.last_error['reason']}"
        if watch.last_error is not None and watch.status == "active" and watch.failures > 0
        else ""
    )
    return (
        f"#{watch.number} {watch.name}: {describe_source(watch.source)}, then "
        f"{describe_then(watch.then)}. {status_text(watch)}.{error}"
    )


def listed(db: sqlite3.Connection) -> str:
    """`watches`: every watch, one line each, or how to make one."""
    watches = all_watches(db)
    if not watches:
        return NONE_YET
    return "\n".join([f"Watches ({len(watches)}):", *map(_line, watches), LIST_END])


def changed_text(change: Literal["pause", "resume", "delete"], watch: Watch) -> str:
    """ "Paused watch #2: Invoices from Dana.": what `watch pause|resume|delete N` did."""
    verb = {"pause": "Paused", "resume": "Resumed", "delete": "Deleted"}[change]
    again = (
        " Its next check records what's there, and only what comes after fires."
        if change == "resume"
        else ""
    )
    return f"{verb} watch #{watch.number}: {watch.name}.{again}"
