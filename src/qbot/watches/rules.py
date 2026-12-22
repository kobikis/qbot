"""Watch rules: the pure part (ported from software-factory's watch-rules.ts and watch-view.ts,
#262). The Owner's chat words, read by the app (never by a model), and the words every Surface
shows. An item a check found (its title, its sender) comes from someone's mail, GitHub or
calendar: untrusted text, cut short, kept on one line, shown as plain text, and never handed to a
Task as the Owner's words.
"""

import json
import re
from dataclasses import dataclass
from typing import Literal

NAME_LIMIT = 60
QUERY_LIMIT = 200
WORDS_LIMIT = 100
INSTRUCTION_LIMIT = 1000
ITEM_TEXT_LIMIT = 200
ITEM_ID_LIMIT = 200
ITEMS_PER_CHECK = 50

GITHUB_WATCH_REASONS = (
    "approval_requested",
    "assign",
    "author",
    "ci_activity",
    "comment",
    "invitation",
    "manual",
    "member_feature_requested",
    "mention",
    "review_requested",
    "security_advisory_credit",
    "security_alert",
    "state_change",
    "subscribed",
    "team_mention",
)
"""The reasons GitHub gives a notification (its REST API's `reason`)."""

WATCH_FORMS = (
    "Say it like `watch mail from:dana@x.com subject:invoice then summarise it and tell me the "
    "amount`, `watch github review_requested owner/repo then tell me` or `watch calendar "
    '"interview" then tell me`. A name in quotes may come first: `watch "Invoices from Dana" '
    "mail from:dana@x.com then tell me`."
)


class WatchRefused(Exception):
    """Words the app can't read as a watch, or one it can't make: the message says why."""


@dataclass(frozen=True)
class Mail:
    """A Gmail search, run through the Gmail MCP connection's `search_threads`."""

    query: str


@dataclass(frozen=True)
class GitHub:
    """The Owner's unread GitHub notifications with this reason, on one repo or any."""

    reason: str
    repo: str | None = None


@dataclass(frozen=True)
class Calendar:
    """Words in the title of a new or changed event on the Owner's calendar."""

    words: str


type Source = Mail | GitHub | Calendar


@dataclass(frozen=True)
class Tell:
    """qbot tells the Owner, in its own words."""


@dataclass(frozen=True)
class Ask:
    """A Task with the Owner's instruction."""

    instruction: str


type Then = Tell | Ask


@dataclass(frozen=True)
class ParsedWatch:
    name: str
    source: Source
    then: Then


@dataclass(frozen=True)
class Item:
    """One item a check found. `id` is Gmail's message id, GitHub's thread id or the event's
    id; `title` and `sender` are someone else's words."""

    id: str
    title: str
    sender: str | None = None
    link: str | None = None
    start: str | None = None
    """ISO-8601: when a calendar event starts."""


@dataclass(frozen=True)
class ListWatches:
    pass


@dataclass(frozen=True)
class ChangeWatch:
    change: Literal["pause", "resume", "delete"]
    number: int


@dataclass(frozen=True)
class MakeWatch:
    words: str


type WatchCommand = ListWatches | ChangeWatch | MakeWatch


def one_line(text: str) -> str:
    return " ".join(text.split())


def cut_text(text: str, limit: int) -> str:
    """Text cut to `limit` characters with "…"."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _unquoted(text: str) -> str:
    quoted = re.fullmatch("[\"\u201c\u201d'\u2018\u2019](.*)[\"\u201c\u201d'\u2018\u2019]", text)
    return (quoted.group(1) if quoted else text).strip()


def _refused(why: str) -> WatchRefused:
    return WatchRefused(f"{why} {WATCH_FORMS}")


_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_NAMED = re.compile(r"[\"“]([^\"“”]+)[\"”]\s*:?\s*")
_THEN = re.compile(r"\s+then(?:\s+|$)", re.I)
_SOURCE = re.compile(r"(mail|gmail|email|github|calendar)\b\s*(.*)", re.I)
_TELL = re.compile(r"(?:just\s+)?(?:tell|notify|ping)\s+me", re.I)


def parse_watch_words(words: str) -> ParsedWatch:
    """The Owner's chat words after `watch` ("mail from:dana subject:invoice then tell me"): a
    source, a condition and what to do. A name in quotes may come first. Everything up to the
    first `then` is the condition; after it, `tell me` is a notice, anything else the
    instruction a Task gets. Raises `WatchRefused`."""
    body = one_line(words)
    name: str | None = None
    if named := _NAMED.match(body):
        name = named.group(1).strip()
        body = body[named.end() :]
    split = _THEN.search(body)
    if split is None:
        raise _refused("A watch says what to look for, then what to do.")
    condition = body[: split.start()].strip()
    raw_then = re.sub(r"[\s.!]+$", "", body[split.end() :]).strip()
    if raw_then == "":
        raise _refused("Say what to do after `then`: `tell me`, or what to ask qbot.")
    found = _SOURCE.fullmatch(condition)
    if found is None:
        raise _refused("A watch looks at mail, github or calendar.")
    kind, rest = found.group(1).lower(), found.group(2).strip()
    source: Source
    if kind == "github":
        parts = rest.split()
        reason = parts[0].lower() if parts else ""
        if reason not in GITHUB_WATCH_REASONS:
            raise _refused(
                f"A GitHub watch needs one of GitHub's reasons: {', '.join(GITHUB_WATCH_REASONS)}."
            )
        repo = parts[1] if len(parts) > 1 else None
        if len(parts) > 2 or (repo is not None and not _REPO.fullmatch(repo)):
            raise _refused("A GitHub watch's repo is owner/name.")
        source = GitHub(reason, repo)
    elif kind == "calendar":
        calendar_words = _unquoted(rest)
        if calendar_words == "":
            raise _refused("A Calendar watch needs the words to look for in an event's title.")
        if len(calendar_words) > WORDS_LIMIT:
            raise WatchRefused(f"A watch's Calendar words are at most {WORDS_LIMIT} characters.")
        source = Calendar(calendar_words)
    else:
        if rest == "":
            raise _refused("A mail watch needs a Gmail search query.")
        if len(rest) > QUERY_LIMIT:
            raise WatchRefused(f"A watch's Gmail query is at most {QUERY_LIMIT} characters.")
        source = Mail(rest)
    then: Then = Tell() if _TELL.fullmatch(raw_then) else Ask(raw_then)
    if isinstance(then, Ask) and len(then.instruction) > INSTRUCTION_LIMIT:
        raise WatchRefused(f"A watch's instruction is at most {INSTRUCTION_LIMIT} characters.")
    return ParsedWatch(cut_text(name or _default_name(source), NAME_LIMIT), source, then)


def watch_key(source: Source, then: Then) -> str:
    """What makes two watches the same (qbot#62): where they look and what they do, but for
    spacing and case; not their names, and not the words they were asked in, so "tell me" and
    "notify me" are one."""
    match source:
        case Mail(query):
            where: list[str | None] = ["mail", one_line(query).casefold()]
        case GitHub(reason, repo):
            where = ["github", reason, None if repo is None else repo.casefold()]
        case Calendar(words):
            where = ["calendar", one_line(words).casefold()]
    does = None if isinstance(then, Tell) else one_line(then.instruction).casefold()
    return json.dumps([where, does])


def _default_name(source: Source) -> str:
    match source:
        case Mail(query):
            return f"mail {query}"
        case GitHub(reason, repo):
            return f"GitHub {reason}" + (f" on {repo}" if repo is not None else "")
        case Calendar(words):
            return f'Calendar "{words}"'


_LIST = re.compile(r"\s*/?(?:watches|watch\s+list|list\s+watches)(?:@\w+)?\s*\??\s*", re.I)
_CHANGE = re.compile(r"\s*/?watch(?:@\w+)?\s+(pause|resume|delete)\s+#?(\d{1,9})\s*", re.I)
_MAKE = re.compile(r"\s*/?watch(?:@\w+)?(?:[\s:,-]+([\s\S]*))?", re.I)


def watch_chat_command(message: str) -> WatchCommand | None:
    """The Owner's `watches`, `watch pause|resume|delete N` or `watch …` in chat; None when
    the message isn't one ("watching the game?" isn't)."""
    if _LIST.fullmatch(message):
        return ListWatches()
    if change := _CHANGE.fullmatch(message):
        verb = change.group(1).lower()
        if verb == "pause" or verb == "resume" or verb == "delete":
            return ChangeWatch(verb, int(change.group(2)))
    if make := _MAKE.fullmatch(message):
        return MakeWatch((make.group(1) or "").strip())
    return None


def describe_source(source: Source) -> str:
    """ "Gmail: from:dana subject:invoice": where a watch looks."""
    match source:
        case Mail(query):
            return f"Gmail: {query}"
        case GitHub(reason, repo):
            return f"GitHub: {reason} on {repo or 'any repo'}"
        case Calendar(words):
            return f'Calendar: "{words}" in an event\'s title'


def describe_then(then: Then) -> str:
    """ "tell me", or the instruction: what a watch does."""
    return "tell me" if isinstance(then, Tell) else f"ask qbot: {then.instruction}"


def item_text(text: str) -> str:
    """An item's untrusted text on one line, cut to the limit."""
    return cut_text(one_line(text), ITEM_TEXT_LIMIT)


def fired_text(name: str, item: Item, when: str | None = None) -> str:
    """ "Watch 'Invoices from Dana': Invoice #42 from Dana": qbot's notice for a "tell me"
    watch, written with no model."""
    title = item_text(item.title) or "(no subject)"
    sender = item_text(item.sender or "")
    said = f"Watch '{name}': {title}" + (f" from {sender}" if sender else "")
    return said + (f", {when}" if when is not None else "")


def safe_id(item_id: str) -> str:
    """An id kept to the characters ids are made of, so nothing else rides along."""
    return re.sub(r"[^A-Za-z0-9_@.:+=-]", "", item_id)[:ITEM_ID_LIMIT]


def safe_link(link: str | None) -> str | None:
    """A GitHub link, or none."""
    ok = link is not None and re.fullmatch(r"https://github\.com/[A-Za-z0-9_./-]+", link)
    return link if ok else None


def task_text(source: Source, instruction: str, item: Item) -> str:
    """An "ask" watch's Task: the Owner's instruction, and the item's id so qbot reads it with
    its usual tools. Never the item's subject or sender, which aren't the Owner's words."""
    item_id = safe_id(item.id)
    match source:
        case Mail():
            return f"{instruction}\n\nThe mail: Gmail message id {item_id}."
        case GitHub():
            link = safe_link(item.link)
            where = f", {link}" if link is not None else ""
            return f"{instruction}\n\nThe GitHub notification: thread id {item_id}{where}."
        case Calendar():
            return f"{instruction}\n\nThe calendar event: Google Calendar event id {item_id}."
