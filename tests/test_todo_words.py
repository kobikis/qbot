"""The Owner's `todo` words and day words (ported from software-factory #263 and #270). They are the
same on every Surface: the web chat, Slack and Telegram all read a message with these."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from qbot.todos.words import (
    TodoWords,
    due_day,
    is_todo_list,
    local_date,
    todo_words,
)


def test_reads_todo_text_with_an_optional_due_date_at_the_end() -> None:
    assert todo_words("todo Buy milk") == TodoWords("Buy milk")
    assert todo_words("  TODO: pay rent due 2026-12-31") == TodoWords("pay rent", "2026-12-31")
    assert todo_words("/todo@qbot_bot call mum") == TodoWords("call mum")


@pytest.mark.parametrize(
    ("message", "text", "due"),
    [
        ("todo call the bank friday", "call the bank", "friday"),
        ("todo Call the bank FRIDAY", "Call the bank", "friday"),
        ("todo pay rent today", "pay rent", "today"),
        ("todo pay rent Tomorrow", "pay rent", "tomorrow"),
        ("todo book the dentist on tue", "book the dentist", "tue"),
        ("todo send the report by Monday", "send the report", "monday"),
        ("todo renew the passport next week", "renew the passport", "next week"),
        ("todo renew the passport by next  week", "renew the passport", "next week"),
        ("todo buy a gift due 25 dec", "buy a gift", "25 dec"),
        ("todo buy a gift due Dec 25th", "buy a gift", "dec 25"),
        ("todo file taxes due 3 April", "file taxes", "3 april"),
        ("todo call mum sunday.", "call mum", "sunday"),
    ],
)
def test_takes_plain_day_words_at_the_end_as_when_its_due_in_any_case(
    message: str, text: str, due: str
) -> None:
    assert todo_words(message) == TodoWords(text, due)


@pytest.mark.parametrize(
    "words",
    [
        "friday",
        "by friday",
        "next week",
        "due 25 dec",
        "tell Dana about friday's demo",
        "friday call the bank",
        "plan the weekday",
        "buy 25 dec",
        "buy a gift due 25 decembers",
    ],
)
def test_reads_day_words_only_at_the_end_and_only_with_words_left_before_them(words: str) -> None:
    assert todo_words(f"todo {words}") == TodoWords(words)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("todo put the laundry out in the sun", TodoWords("put the laundry out in the sun")),
        ("todo see where the cat sat", TodoWords("see where the cat sat")),
        ("todo send a card to the newly wed", TodoWords("send a card to the newly wed")),
        ("todo call mum on sun", TodoWords("call mum", "sun")),
        ("todo finish the deck by Sat", TodoWords("finish the deck", "sat")),
        ("todo pay the plumber due wed", TodoWords("pay the plumber", "wed")),
        ("todo call mum Sunday", TodoWords("call mum", "sunday")),
        ("todo call mum fri", TodoWords("call mum", "fri")),
    ],
)
def test_reads_sun_sat_and_wed_which_are_words_too_as_days_only_after_on_by_or_due(
    message: str, expected: TodoWords
) -> None:
    assert todo_words(message) == expected


def test_isnt_fooled_by_other_words_that_start_the_same() -> None:
    assert todo_words("todos") is None
    assert todo_words("todoist sync") is None
    assert todo_words("what's on my todo list?") is None
    assert is_todo_list("todos")
    assert is_todo_list("/todos")
    assert is_todo_list("todo list")
    assert is_todo_list("To-dos?")
    assert not is_todo_list("todo buy milk")


@pytest.mark.parametrize(
    "message", ["todo", "Todo", " /todo ", "/todo@qbot_bot", "todo:", "todo?", "to-do", "Todos."]
)
def test_todo_with_nothing_after_it_asks_for_the_list(message: str) -> None:
    assert is_todo_list(message)
    assert todo_words(message) is None


# Friday 18 December 2026.
TODAY = "2026-12-18"


@pytest.mark.parametrize(
    ("words", "today", "day"),
    [
        ("today", TODAY, "2026-12-18"),
        ("Tomorrow", TODAY, "2026-12-19"),
        ("next week", TODAY, "2026-12-21"),
        ("next week", "2026-12-21", "2026-12-28"),
        ("tomorrow", "2026-12-31", "2027-01-01"),
    ],
)
def test_reads_today_tomorrow_and_next_week_as_snooze_does_the_monday_after_today(
    words: str, today: str, day: str
) -> None:
    assert due_day(words, today) == day


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("saturday", "2026-12-19"),
        ("mon", "2026-12-21"),
        ("Thursday", "2026-12-24"),
        ("fri", "2026-12-25"),
        ("friday", "2026-12-25"),
    ],
)
def test_reads_a_weekday_as_the_next_such_day_after_today_todays_own_a_week_on(
    words: str, day: str
) -> None:
    assert due_day(words, TODAY) == day


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("25 dec", "2026-12-25"),
        ("dec 25", "2026-12-25"),
        ("18 december", "2026-12-18"),
        ("17 dec", "2027-12-17"),
        ("jan 2nd", "2027-01-02"),
        ("2026-12-31", "2026-12-31"),
    ],
)
def test_reads_a_day_and_month_as_this_years_or_next_years_once_it_has_passed(
    words: str, day: str
) -> None:
    assert due_day(words, TODAY) == day


@pytest.mark.parametrize("words", ["31 feb", "29 feb", "2026-02-30", "someday", ""])
def test_names_no_day_for_anything_else_or_a_date_that_isnt_one(words: str) -> None:
    assert due_day(words, TODAY) is None


def test_today_is_the_owners_day_ahead_of_utc() -> None:
    # 00:30 on Friday 18 December in Jerusalem, still Thursday in UTC.
    now = datetime(2026, 12, 17, 22, 30, tzinfo=UTC)
    today = local_date(now, ZoneInfo("Asia/Jerusalem"))

    assert today == "2026-12-18"
    assert [due_day(w, today) for w in ["friday", "tomorrow", "next week", "25 dec", "today"]] == [
        "2026-12-25",
        "2026-12-19",
        "2026-12-21",
        "2026-12-25",
        "2026-12-18",
    ]


def test_today_is_the_owners_day_behind_utc_too() -> None:
    # 21:00 on Thursday 17 December in Los Angeles, already Friday in UTC.
    now = datetime(2026, 12, 18, 5, 0, tzinfo=UTC)
    today = local_date(now, ZoneInfo("America/Los_Angeles"))

    assert due_day("friday", today) == "2026-12-18"
    assert due_day("Today", today) == "2026-12-17"
