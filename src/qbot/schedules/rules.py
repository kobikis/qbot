"""When a Schedule runs, in the Owner's time zone: once, every day, on weekdays, weekly on given
days, or monthly on a date. Times are "08:00", 24-hour. Also how the Owner says one in chat
(`schedule every monday 8:00 …`), and the optional skip check that runs first.

Ported from software-factory's schedule-rules.ts. Everything here is plain values and pure
functions: what the UI or the Owner's words sent is checked here, and the words are the ones
every Surface shows.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

type Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: tuple[Weekday, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

TEXT_LIMIT = 4000
CHECK_LIMIT = 200


class ScheduleError(Exception):
    """A Schedule can't be made or changed: the message is the Owner's words for why."""


@dataclass(frozen=True)
class Once:
    date: str
    """"2026-12-24", in the Owner's time zone."""
    time: str
    kind: Literal["once"] = "once"


@dataclass(frozen=True)
class Daily:
    time: str
    kind: Literal["daily"] = "daily"


@dataclass(frozen=True)
class Weekdays:
    time: str
    kind: Literal["weekdays"] = "weekdays"


@dataclass(frozen=True)
class Weekly:
    days: tuple[Weekday, ...]
    time: str
    kind: Literal["weekly"] = "weekly"


@dataclass(frozen=True)
class Monthly:
    day: int
    """1–31; a shorter month runs on its last day."""
    time: str
    kind: Literal["monthly"] = "monthly"


type Rule = Once | Daily | Weekdays | Weekly | Monthly


@dataclass(frozen=True)
class SkipCheck:
    """A free check before a run wakes the model: qbot counts the Owner's unread mail, from a
    sender and/or matching some words. None found skips the run."""

    sender: str | None = None
    matching: str | None = None


_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _is_date(value: str) -> bool:
    if not _DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def check_rule(value: object) -> Rule:
    """A rule as the UI sent it (untrusted JSON), checked: days in week order, once each."""
    if not isinstance(value, dict):
        raise ScheduleError("A schedule needs a rule saying when it runs.")
    fields = cast(dict[str, Any], value)
    kind = fields.get("kind")
    if kind not in ("once", "daily", "weekdays", "weekly", "monthly"):
        raise ScheduleError("A schedule repeats once, every day, on weekdays, weekly or monthly.")
    time = fields.get("time")
    if not isinstance(time, str) or not _TIME.fullmatch(time):
        raise ScheduleError("A schedule's time must look like 08:00.")
    match kind:
        case "daily":
            return Daily(time)
        case "weekdays":
            return Weekdays(time)
        case "weekly":
            days = fields.get("days")
            if not isinstance(days, list) or not all(
                day in WEEKDAYS for day in cast(list[object], days)
            ):
                raise ScheduleError(
                    f"A weekly schedule's days must be some of {', '.join(WEEKDAYS)}."
                )
            if not days:
                raise ScheduleError("A weekly schedule needs at least one day.")
            return Weekly(tuple(day for day in WEEKDAYS if day in days), time)
        case "monthly":
            day = fields.get("day")
            if type(day) is not int or not 1 <= day <= 31:
                raise ScheduleError("A monthly schedule runs on a day from 1 to 31.")
            return Monthly(day, time)
        case _:
            on = fields.get("date")
            if not isinstance(on, str) or not _is_date(on):
                raise ScheduleError("A one-off schedule needs a date like 2026-12-24.")
            return Once(on, time)


def check_skip_check(value: object) -> SkipCheck | None:
    """A skip check as the UI sent it (untrusted JSON), checked; None means none."""
    if value is None:
        return None
    if not isinstance(value, dict) or cast(dict[str, Any], value).get("kind") != "unread-mail":
        raise ScheduleError("A skip check counts unread mail from a sender or matching some words.")
    fields = cast(dict[str, Any], value)
    sender, matching = fields.get("from"), fields.get("matching")
    if sender is not None and not isinstance(sender, str):
        raise ScheduleError("A skip check's sender must be text.")
    if matching is not None and not isinstance(matching, str):
        raise ScheduleError("A skip check's words must be text.")
    return skip_check(sender, matching)


def skip_check(sender: str | None, matching: str | None) -> SkipCheck | None:
    """A skip check from a sender and words, tidied; None when both are empty."""
    tidy_sender, tidy_matching = _one_line(sender or ""), _one_line(matching or "")
    if tidy_sender == "" and tidy_matching == "":
        return None
    if len(tidy_sender) > CHECK_LIMIT or len(tidy_matching) > CHECK_LIMIT:
        raise ScheduleError(
            f"A skip check's sender and words are at most {CHECK_LIMIT} characters each."
        )
    return SkipCheck(sender=tidy_sender or None, matching=tidy_matching or None)


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _days_in_month(year: int, month: int) -> int:
    first_of_next = date(year + month // 12, month % 12 + 1, 1)
    return (first_of_next - timedelta(days=1)).day


def _zoned(on: date, time: str, zone: ZoneInfo) -> datetime:
    """The moment the zone's wall clock shows `time` on `on`."""
    hours, minutes = (int(part) for part in time.split(":"))
    return datetime(on.year, on.month, on.day, hours, minutes, tzinfo=zone).astimezone(UTC)


def _on_day(rule: Daily | Weekdays | Weekly | Monthly, on: date) -> bool:
    weekday = WEEKDAYS[on.weekday()]
    match rule:
        case Daily():
            return True
        case Weekdays():
            return weekday not in ("sat", "sun")
        case Weekly(days=days):
            return weekday in days
        case Monthly(day=day):
            return on.day == min(day, _days_in_month(on.year, on.month))


def local_date(at: datetime, time_zone: str) -> date:
    """The calendar day `at` falls on in the time zone."""
    return at.astimezone(ZoneInfo(time_zone)).date()


def next_run(rule: Rule, after: datetime, time_zone: str) -> datetime | None:
    """The Schedule's first run after `after` (never at it), in UTC; None once a one-off has
    passed."""
    zone = ZoneInfo(time_zone)
    if isinstance(rule, Once):
        at = _zoned(date.fromisoformat(rule.date), rule.time, zone)
        return at if at > after else None
    today = local_date(after, time_zone)
    # A monthly rule finds its day within two months; every other within a week.
    for offset in range(62):
        on = today + timedelta(days=offset)
        if not _on_day(rule, on):
            continue
        at = _zoned(on, rule.time, zone)
        if at > after:
            return at
    return None


_DAY_NAMES: dict[Weekday, str] = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}


def _ordinal(day: int) -> str:
    if 11 <= day % 100 <= 13:
        return f"{day}th"
    return f"{day}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th') }"


def _joined(items: list[str]) -> str:
    return items[0] if len(items) <= 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def describe_rule(rule: Rule) -> str:
    """ "every Monday and Wednesday at 08:30": the rule in the words every Surface shows."""
    match rule:
        case Once():
            return f"once, on {rule.date} at {rule.time}"
        case Daily():
            return f"every day at {rule.time}"
        case Weekdays():
            return f"every weekday at {rule.time}"
        case Weekly():
            return f"every {_joined([_DAY_NAMES[day] for day in rule.days])} at {rule.time}"
        case Monthly():
            return f"on the {_ordinal(rule.day)} of every month at {rule.time}"


def describe_skip_check(check: SkipCheck) -> str:
    """'only if there's unread mail from dana@example.com matching "invoice"'"""
    words = ["only if there's unread mail"]
    if check.sender is not None:
        words.append(f"from {check.sender}")
    if check.matching is not None:
        words.append(f'matching "{check.matching}"')
    return " ".join(words)


def rule_json(rule: Rule) -> dict[str, Any]:
    """The rule as the API sends it and the database keeps it."""
    match rule:
        case Once():
            return {"kind": "once", "date": rule.date, "time": rule.time}
        case Daily() | Weekdays():
            return {"kind": rule.kind, "time": rule.time}
        case Weekly():
            return {"kind": "weekly", "days": list(rule.days), "time": rule.time}
        case Monthly():
            return {"kind": "monthly", "day": rule.day, "time": rule.time}


def skip_check_json(check: SkipCheck | None) -> dict[str, str] | None:
    if check is None:
        return None
    fields = {"kind": "unread-mail"}
    if check.sender is not None:
        fields["from"] = check.sender
    if check.matching is not None:
        fields["matching"] = check.matching
    return fields


def schedule_key(rule: Rule, text: str, skip_if: SkipCheck | None, time_zone: str) -> str:
    """What makes two Schedules the same (qbot#62): the same parsed rule, skip check and time
    zone, and the same Task text but for spacing and case. Not the words they were asked in, so
    "every day at 9" and "daily 9:00" are one."""
    check = skip_check_json(skip_if)
    return json.dumps(
        [
            rule_json(rule),
            _one_line(text).casefold(),
            None if check is None else {k: v.casefold() for k, v in check.items()},
            time_zone,
        ],
        sort_keys=True,
    )


_SCHEDULE = re.compile(r"\s*schedule\b[\s:,-]*(.*)", re.IGNORECASE | re.DOTALL)


def schedule_words(text: str) -> str | None:
    """The Owner's words after `schedule`, when a chat message asks for a Schedule."""
    found = _SCHEDULE.fullmatch(text)
    return found.group(1).strip() if found else None


_DAY_WORDS: dict[str, Weekday] = {}
for _day in WEEKDAYS:
    _name = _DAY_NAMES[_day].lower()
    for _word in (_day, _name, f"{_name}s"):
        _DAY_WORDS[_word] = _day
_DAY_WORDS.update({"tues": "tue", "thur": "thu", "thurs": "thu"})

NOT_WHEN = (
    "Couldn't tell when to run it. Say it like `schedule every monday 8:00 …`, "
    "`schedule every day at 9 …`, `schedule tomorrow at 9 …` or "
    "`schedule every month on the 1st at 9:00 …`."
)
NO_TEXT = "Say what qbot should do, after when: `schedule every day at 9 summarise my mail`."

_LEADING_TIME = re.compile(r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?=[\s,.;:-]|$)", re.I)


def _leading_time(words: str) -> tuple[str, str] | None:
    """The time at the start of `words` ("8", "8:30", "5:30pm", "at 17:00"), and what follows."""
    found = _LEADING_TIME.match(words)
    if not found:
        return None
    hours = int(found.group(1))
    minutes = 0 if found.group(2) is None else int(found.group(2))
    half = found.group(3)
    if half is not None:
        if not 1 <= hours <= 12:
            return None
        hours = hours % 12 + (12 if half.lower() == "pm" else 0)
    if hours > 23 or minutes > 59:
        return None
    return f"{hours:02d}:{minutes:02d}", words[found.end() :]


@dataclass(frozen=True)
class _Repeat:
    kind: Literal["once", "daily", "weekdays", "weekly", "monthly"]
    days: tuple[Weekday, ...] = ()
    day: int = 0
    on: str = ""

    def at(self, time: str) -> Rule:
        match self.kind:
            case "once":
                return Once(self.on, time)
            case "daily":
                return Daily(time)
            case "weekdays":
                return Weekdays(time)
            case "weekly":
                return Weekly(self.days, time)
            case "monthly":
                return Monthly(self.day, time)


_DAILY = re.compile(r"(?:every\s+day|each\s+day|daily)\s+", re.I)
_WEEKDAYS = re.compile(r"(?:every\s+week\s*day|every\s+work\s*day|on\s+weekdays|weekdays)\s+", re.I)
_MONTHLY = re.compile(
    r"(?:every\s+month|monthly)\s+on\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+", re.I
)
_WEEKLY = re.compile(r"every\s+([a-z]+(?:\s*(?:,|\band\b|&)\s*[a-z]+)*)\s+", re.I)
_DAY_LIST = re.compile(r"\s*(?:,|\band\b|&)\s*", re.I)
_TODAY = re.compile(r"(today|tomorrow)\s+", re.I)
_ON_DATE = re.compile(r"on\s+(\d{4}-\d{2}-\d{2})\s+", re.I)


def _leading_repeat(words: str, now: datetime, time_zone: str) -> tuple[_Repeat, str] | None:
    """The repeat at the start of `words`, and what follows it."""
    if found := _DAILY.match(words):
        return _Repeat("daily"), words[found.end() :]
    if found := _WEEKDAYS.match(words):
        return _Repeat("weekdays"), words[found.end() :]
    if found := _MONTHLY.match(words):
        day = int(found.group(1))
        if not 1 <= day <= 31:
            return None
        return _Repeat("monthly", day=day), words[found.end() :]
    if found := _WEEKLY.match(words):
        names = [_DAY_WORDS.get(name.lower()) for name in _DAY_LIST.split(found.group(1))]
        if any(name is None for name in names):
            return None
        days: tuple[Weekday, ...] = tuple(day for day in WEEKDAYS if day in names)
        return _Repeat("weekly", days=days), words[found.end() :]
    if found := _TODAY.match(words):
        today = local_date(now, time_zone)
        on = today + timedelta(days=1 if found.group(1).lower() == "tomorrow" else 0)
        return _Repeat("once", on=on.isoformat()), words[found.end() :]
    if (found := _ON_DATE.match(words)) and _is_date(found.group(1)):
        return _Repeat("once", on=found.group(1)), words[found.end() :]
    return None


_SKIP = re.compile(
    r"\s+only\s+if\s+(?:there(?:'s|’s|\s+is|\s+are)\s+)?(?:any\s+)?unread\s+(?:e-?mails?|mails?)"
    r"\s+(from|matching|about)\s+(.+?)\s*\.?\s*$",
    re.I,
)


@dataclass(frozen=True)
class ChatSchedule:
    rule: Rule
    text: str
    skip_if: SkipCheck | None


def parse_schedule_words(words: str, now: datetime, time_zone: str) -> ChatSchedule:
    """The Owner's chat words after `schedule` ("every monday 8:00 summarise my mail",
    "tomorrow at 9, remind me …") as a rule and the Task's text, with an optional trailing
    "only if there's unread mail from …" skip check. Today and tomorrow are in the time zone."""
    body = _one_line(words)
    skip_if: SkipCheck | None = None
    if skip := _SKIP.search(body):
        value = skip.group(2)[:CHECK_LIMIT]
        by_sender = skip.group(1).lower() == "from"
        skip_if = SkipCheck(sender=value) if by_sender else SkipCheck(matching=value)
        body = body[: skip.start()]
    repeat = _leading_repeat(f"{body} ", now, time_zone)
    timed = repeat and _leading_time(repeat[1].strip())
    if not repeat or not timed:
        raise ScheduleError(NOT_WHEN)
    text = re.sub(r"^[\s,.;:-]+", "", timed[1]).strip()
    if text == "":
        raise ScheduleError(NO_TEXT)
    return ChatSchedule(rule=repeat[0].at(timed[0]), text=text, skip_if=skip_if)
