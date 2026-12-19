"""Which Claude model a request runs on, and the monthly limit's arithmetic: the pure rules
(`qbot.model.routing`, `qbot.model.monthly`)."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from qbot.model import monthly
from qbot.model.routing import is_harder, model_prefix

JERUSALEM = ZoneInfo("Asia/Jerusalem")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")


@pytest.mark.parametrize(
    ("text", "model", "rest"),
    [
        ("haiku: what's the time in Lisbon?", "claude-haiku-5-5", "what's the time in Lisbon?"),
        ("Sonnet:plan my week", "claude-sonnet-5-5", "plan my week"),
        ("  OPUS:  write the essay\nwith care", "claude-opus-5-5", "write the essay\nwith care"),
    ],
)
def test_a_message_starting_with_a_model_name_runs_on_it_without_the_prefix(
    text: str, model: str, rest: str
) -> None:
    assert model_prefix(text) == (model, rest)


@pytest.mark.parametrize(
    "text",
    [
        "what's haiku: a poem?",
        "haiku",
        "haiku:",
        "haiku:   ",
        "gpt: hello",
        "sonnets: of Shakespeare",
    ],
)
def test_anything_else_keeps_its_words_and_picks_no_model(text: str) -> None:
    assert model_prefix(text) == (None, text)


@pytest.mark.parametrize(
    ("answer", "harder"),
    [
        ("harder", True),
        ("Harder.", True),
        (" HARDER\n", True),
        ("routine", False),
        ("Routine", False),
        ("I think this is harder", False),
        ("", False),
    ],
)
def test_only_a_harder_answer_picks_the_model_for_harder_requests(
    answer: str, harder: bool
) -> None:
    assert is_harder(answer) is harder


def test_the_month_starts_on_the_1st_in_the_owners_time_zone() -> None:
    # 31 Dec 23:30 in UTC is already 1 January in Jerusalem (UTC+2).
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)

    assert monthly.month_start(now, JERUSALEM) == datetime(2027, 1, 1, tzinfo=JERUSALEM)
    assert monthly.month_start(now, UTC) == datetime(2026, 12, 1, tzinfo=UTC)
    assert monthly.next_month(now, JERUSALEM) == datetime(2027, 2, 1, tzinfo=JERUSALEM)
    assert monthly.next_month(now, UTC) == datetime(2027, 1, 1, tzinfo=UTC)


def test_the_month_ends_on_the_1st_in_the_owners_time_zone_too() -> None:
    # 1 Dec 05:00 in UTC is still 30 November in Los Angeles (UTC-8).
    now = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)

    assert monthly.month_start(now, LOS_ANGELES) == datetime(2026, 11, 1, tzinfo=LOS_ANGELES)
    assert monthly.next_month(now, LOS_ANGELES) == datetime(2026, 12, 1, tzinfo=LOS_ANGELES)


@pytest.mark.parametrize(
    ("usd", "problem"),
    [
        (10, None),
        (1, None),
        (500, None),
        (25.5, None),
        (0.99, "The monthly limit is from $1 to $500."),
        (500.01, "The monthly limit is from $1 to $500."),
        (10.005, "The monthly limit is in whole cents, like 10 or 25.50."),
        (float("nan"), "The monthly limit is a number of dollars, like 10 or 25.50."),
    ],
)
def test_the_monthly_limit_is_dollars_and_whole_cents_from_1_to_500(
    usd: float, problem: str | None
) -> None:
    assert monthly.limit_problem(usd) == problem


def test_the_limit_reached_words_name_the_spend_the_limit_and_when_it_starts_again() -> None:
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)

    assert monthly.limit_reached(10.0237, 10, now, JERUSALEM) == (
        "qbot has spent $10.02 of its $10 monthly limit for Claude. Raise the limit in "
        "Settings → Model, or wait until 1 February."
    )
    assert monthly.limit_reached(12.5, 12.5, now, UTC) == (
        "qbot has spent $12.50 of its $12.50 monthly limit for Claude. Raise the limit in "
        "Settings → Model, or wait until 1 January."
    )
