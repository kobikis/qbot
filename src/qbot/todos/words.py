"""The Owner's to-do words, the same on every Surface (web chat, Slack, Telegram): `todo <text>`
with day words at the end, `todos`, and the day those words name in the Owner's time zone.

Ported from software-factory's todo-lines.ts (#263, #270). Pure: no database, no clock.
"""

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Days of the week from Sunday, each with the short names the Owner may use.
_WEEKDAY_WORDS: tuple[tuple[str, ...], ...] = (
    ("sunday", "sun"),
    ("monday", "mon"),
    ("tuesday", "tue", "tues"),
    ("wednesday", "wed"),
    ("thursday", "thu", "thur", "thurs"),
    ("friday", "fri"),
    ("saturday", "sat"),
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WEEKDAY = "|".join(word for names in _WEEKDAY_WORDS for word in names)
# Short names that are words too ("in the sun"): a day only after "on", "by" or "due".
_ALSO_WORDS = {"sun", "sat", "wed"}
_BARE_WEEKDAY = "|".join(
    word for names in _WEEKDAY_WORDS for word in names if word not in _ALSO_WORDS
)
_MONTH = (
    "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    "|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_ORDINAL = "(?:st|nd|rd|th)?"
# A day and month, either way round: "25 dec", "dec 25th".
_DAY_AND_MONTH = re.compile(
    rf"(?:(\d{{1,2}}){_ORDINAL}\s+({_MONTH})|({_MONTH})\s+(\d{{1,2}}){_ORDINAL})", re.I
)
# The day words a `todo` may end with, after at least one other word: today, tomorrow, a weekday
# or next week (each optionally after "on", "by" or "due"; "sun", "sat" and "wed" only after one),
# or "due" and a date ("2026-12-25", "25 dec", "dec 25").
_TRAILING_DAY = re.compile(
    rf"(.*?\S)\s+(?:"
    rf"(?:on|by|due)\s+(today|tomorrow|{_WEEKDAY}|next\s+week)"
    rf"|(today|tomorrow|{_BARE_WEEKDAY}|next\s+week)"
    rf"|due\s+(\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}{_ORDINAL}\s+(?:{_MONTH})"
    rf"|(?:{_MONTH})\s+\d{{1,2}}{_ORDINAL})"
    rf")\s*\.?",
    re.I | re.S,
)
_TODO = re.compile(r"\s*/?todo(?:@\w+)?(?:[\s:,-]+(.*))?", re.I | re.S)
_TODO_LIST = re.compile(r"\s*/?(?:todos|todo\s+list|to-dos|list\s+todos)(?:@\w+)?\s*\??\s*", re.I)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class TodoWords:
    """A `todo` message: the to-do's words, and the day words it ended with, lower case."""

    text: str
    due: str | None = None


def todo_words(message: str) -> TodoWords | None:
    """The Owner's `todo <text>`: the words after `todo`, with day words at the end taken as when
    it's due (read them with `due_day`). Only when a word is left before them, so `todo friday` is
    the to-do "friday". None when the message isn't one; `todos` (the list) isn't one."""
    match = _TODO.fullmatch(message)
    if match is None:
        return None
    words = (match[1] or "").strip()
    when = _TRAILING_DAY.fullmatch(words)
    # "todo by friday" leaves no words of its own before the day.
    if when is None or re.fullmatch(r"on|by|due", when[1], re.I):
        return TodoWords(words)
    said = when[2] or when[3] or when[4]
    due = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", " ".join(said.split()), count=1, flags=re.I)
    return TodoWords(when[1].strip(), due.lower())


def is_todo_list(message: str) -> bool:
    """The Owner's `todos` (or `/todos`, `todo list`): list the open to-dos."""
    return _TODO_LIST.fullmatch(message) is not None


def is_calendar_date(text: str) -> bool:
    """Whether `text` is `YYYY-MM-DD` and a real calendar day."""
    if not _ISO_DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _add_days(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def due_day(words: str, today: str) -> str | None:
    """The day a to-do's day words name, from `today` (`YYYY-MM-DD` in the Owner's time zone):
    "today", "tomorrow", a weekday (the next one after today, so today's own is a week on),
    "next week" (the Monday after today, as Snooze means it), a day and month (this year's, or
    next year's once it has passed) or a date. None for anything else, or a day that isn't one."""
    said = " ".join(words.split()).lower()
    if is_calendar_date(said):
        return said
    if said == "today":
        return today
    if said == "tomorrow":
        return _add_days(today, 1)
    weekday = (date.fromisoformat(today).weekday() + 1) % 7  # Sunday is 0
    if said == "next week":
        return _add_days(today, (8 - weekday) % 7 or 7)
    for named, names in enumerate(_WEEKDAY_WORDS):
        if said in names:
            return _add_days(today, (named - weekday + 7) % 7 or 7)
    match = _DAY_AND_MONTH.fullmatch(said)
    if match is None:
        return None
    month_word = match[2] or match[3]
    month = next(index for index, name in enumerate(_MONTHS, 1) if month_word.startswith(name))
    day = int(match[1] or match[4])
    year = int(today[:4])
    this_year = f"{year}-{month:02d}-{day:02d}"
    due = this_year if this_year >= today else f"{year + 1}-{month:02d}-{day:02d}"
    return due if is_calendar_date(due) else None


def owner_zone() -> tzinfo | None:
    """The Owner's time zone: `QBOT_TIME_ZONE` (an IANA name, e.g. Asia/Jerusalem) when set, else
    None, meaning the Mac's own (qbot runs on the Owner's Mac)."""
    name = os.environ.get("QBOT_TIME_ZONE", "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return None


def local_date(now: datetime, zone: tzinfo | None) -> str:
    """`YYYY-MM-DD` of `now` in `zone` (None: the Mac's own time zone)."""
    return (now.astimezone(zone) if zone is not None else now.astimezone()).date().isoformat()
