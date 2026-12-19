"""Schedule rules: when a Schedule runs, in the Owner's time zone, and how the Owner says it.
Ported from software-factory's schedule-rules.test.ts."""

from datetime import UTC, datetime
from typing import Any

import pytest

from qbot.schedules.rules import (
    Daily,
    Monthly,
    Once,
    ScheduleError,
    SkipCheck,
    Weekdays,
    Weekly,
    check_rule,
    check_skip_check,
    describe_rule,
    describe_skip_check,
    next_run,
    parse_schedule_words,
    schedule_words,
)

TZ = "Asia/Jerusalem"
# Thursday 3 December 2026, 07:00 in Jerusalem (05:00 UTC).
THURSDAY_7AM = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _next(rule: Any, after: datetime = THURSDAY_7AM, tz: str = TZ) -> datetime | None:
    return next_run(rule, after, tz)


class TestWhenAScheduleRunsNext:
    def test_every_day_todays_time_if_still_ahead_else_tomorrows(self) -> None:
        assert _next(Daily("08:00")) == _utc("2026-12-03T06:00")
        assert _next(Daily("06:30")) == _utc("2026-12-04T04:30")

    def test_never_at_the_very_moment_it_is_asked_from(self) -> None:
        assert _next(Daily("07:00")) == _utc("2026-12-04T05:00")

    def test_on_weekdays_friday_then_monday(self) -> None:
        friday_9am = _utc("2026-12-04T07:00")
        assert _next(Weekdays("08:00"), friday_9am) == _utc("2026-12-07T06:00")

    def test_weekly_on_given_days(self) -> None:
        assert _next(Weekly(("mon", "sat"), "08:00")) == _utc("2026-12-05T06:00")
        assert _next(Weekly(("thu",), "06:00")) == _utc("2026-12-10T04:00")

    def test_monthly_on_a_date_on_the_months_last_day_when_it_is_shorter(self) -> None:
        assert _next(Monthly(15, "09:00")) == _utc("2026-12-15T07:00")
        assert _next(Monthly(1, "09:00")) == _utc("2027-01-01T07:00")
        after_jan_31 = _utc("2027-01-31T12:00")
        assert _next(Monthly(31, "09:00"), after_jan_31) == _utc("2027-02-28T07:00")

    def test_once_at_its_time_and_never_again_after_it(self) -> None:
        rule = Once("2026-12-04", "09:00")
        assert _next(rule) == _utc("2026-12-04T07:00")
        assert _next(rule, _utc("2026-12-04T07:00")) is None

    def test_keeps_8am_in_the_owners_time_zone_across_a_clock_change(self) -> None:
        # British Summer Time starts on Sunday 29 March 2026.
        saturday = _utc("2026-03-28T12:00")
        assert _next(Daily("08:00"), saturday, "Europe/London") == _utc("2026-03-29T07:00")


class TestCheckingARuleSentByTheUi:
    def test_takes_the_rules_it_knows_days_in_week_order(self) -> None:
        rule = check_rule({"kind": "weekly", "days": ["fri", "mon"], "time": "08:00"})
        assert rule == Weekly(("mon", "fri"), "08:00")
        assert check_rule({"kind": "once", "date": "2026-12-24", "time": "09:00"}) == Once(
            "2026-12-24", "09:00"
        )
        assert check_rule({"kind": "monthly", "day": 31, "time": "23:59"}) == Monthly(31, "23:59")

    @pytest.mark.parametrize(
        ("rule", "error"),
        [
            (
                {"kind": "hourly", "time": "08:00"},
                "A schedule repeats once, every day, on weekdays, weekly or monthly.",
            ),
            ({"kind": "daily", "time": "8"}, "A schedule's time must look like 08:00."),
            ({"kind": "daily", "time": "24:00"}, "A schedule's time must look like 08:00."),
            (
                {"kind": "weekly", "days": [], "time": "08:00"},
                "A weekly schedule needs at least one day.",
            ),
            (
                {"kind": "weekly", "days": ["funday"], "time": "08:00"},
                "A weekly schedule's days must be some of mon, tue, wed, thu, fri, sat, sun.",
            ),
            (
                {"kind": "monthly", "day": 32, "time": "08:00"},
                "A monthly schedule runs on a day from 1 to 31.",
            ),
            (
                {"kind": "monthly", "day": True, "time": "08:00"},
                "A monthly schedule runs on a day from 1 to 31.",
            ),
            (
                {"kind": "once", "date": "4 Dec", "time": "08:00"},
                "A one-off schedule needs a date like 2026-12-24.",
            ),
            (
                {"kind": "once", "date": "2026-02-30", "time": "08:00"},
                "A one-off schedule needs a date like 2026-12-24.",
            ),
            ("daily", "A schedule needs a rule saying when it runs."),
        ],
    )
    def test_refuses(self, rule: object, error: str) -> None:
        with pytest.raises(ScheduleError) as refused:
            check_rule(rule)
        assert str(refused.value) == error


class TestCheckingASkipCheck:
    def test_none_or_empty_means_none(self) -> None:
        assert check_skip_check(None) is None
        assert check_skip_check({"kind": "unread-mail", "from": " ", "matching": ""}) is None

    def test_takes_a_sender_and_words_tidied(self) -> None:
        check = check_skip_check(
            {"kind": "unread-mail", "from": " dana@example.com ", "matching": "big   invoice"}
        )
        assert check == SkipCheck(sender="dana@example.com", matching="big invoice")

    @pytest.mark.parametrize(
        ("value", "error"),
        [
            (
                {"kind": "read-mail"},
                "A skip check counts unread mail from a sender or matching some words.",
            ),
            ({"kind": "unread-mail", "from": 3}, "A skip check's sender must be text."),
            ({"kind": "unread-mail", "matching": ["x"]}, "A skip check's words must be text."),
            (
                {"kind": "unread-mail", "from": "x" * 201},
                "A skip check's sender and words are at most 200 characters each.",
            ),
        ],
    )
    def test_refuses(self, value: object, error: str) -> None:
        with pytest.raises(ScheduleError) as refused:
            check_skip_check(value)
        assert str(refused.value) == error


class TestAScheduleInWords:
    @pytest.mark.parametrize(
        ("rule", "words"),
        [
            (Daily("08:00"), "every day at 08:00"),
            (Weekdays("08:00"), "every weekday at 08:00"),
            (Weekly(("mon", "wed"), "08:30"), "every Monday and Wednesday at 08:30"),
            (Weekly(("mon", "wed", "fri"), "08:30"), "every Monday, Wednesday and Friday at 08:30"),
            (Monthly(1, "09:00"), "on the 1st of every month at 09:00"),
            (Monthly(22, "09:00"), "on the 22nd of every month at 09:00"),
            (Monthly(13, "09:00"), "on the 13th of every month at 09:00"),
            (Once("2026-12-24", "09:00"), "once, on 2026-12-24 at 09:00"),
        ],
    )
    def test_reads(self, rule: Any, words: str) -> None:
        assert describe_rule(rule) == words

    def test_a_skip_check_reads(self) -> None:
        check = SkipCheck(sender="dana@example.com", matching="invoice")
        assert describe_skip_check(check) == (
            'only if there\'s unread mail from dana@example.com matching "invoice"'
        )


class TestSchedulesTypedInChat:
    def test_are_the_words_after_schedule(self) -> None:
        assert schedule_words("schedule every monday 8:00 summarise my mail") == (
            "every monday 8:00 summarise my mail"
        )
        assert schedule_words("  Schedule: tomorrow at 9 remind me") == "tomorrow at 9 remind me"
        assert schedule_words("scheduled meetings this week?") is None
        assert schedule_words("what is my schedule") is None

    @pytest.mark.parametrize(
        ("words", "rule", "text"),
        [
            (
                "every monday 8:00 summarise unread mail from my manager",
                Weekly(("mon",), "08:00"),
                "summarise unread mail from my manager",
            ),
            (
                "every Monday and Thursday at 5:30pm check the news",
                Weekly(("mon", "thu"), "17:30"),
                "check the news",
            ),
            (
                "every mon, wed, fri at 7am weather",
                Weekly(("mon", "wed", "fri"), "07:00"),
                "weather",
            ),
            ("every day at 9 what's on my calendar", Daily("09:00"), "what's on my calendar"),
            ("daily 18:00 summarise today", Daily("18:00"), "summarise today"),
            ("every weekday at 8:15 standup notes", Weekdays("08:15"), "standup notes"),
            ("weekdays 8 standup notes", Weekdays("08:00"), "standup notes"),
            ("every month on the 1st at 9:00 invoices", Monthly(1, "09:00"), "invoices"),
            ("monthly on 15 at 10 pay the rent", Monthly(15, "10:00"), "pay the rent"),
            (
                "tomorrow at 9, remind me what's on my calendar",
                Once("2026-12-04", "09:00"),
                "remind me what's on my calendar",
            ),
            ("today at 12pm lunch spots", Once("2026-12-03", "12:00"), "lunch spots"),
            ("on 2026-12-24 at 9:00 gift ideas", Once("2026-12-24", "09:00"), "gift ideas"),
        ],
    )
    def test_parse(self, words: str, rule: Any, text: str) -> None:
        parsed = parse_schedule_words(words, THURSDAY_7AM, TZ)
        assert (parsed.rule, parsed.text, parsed.skip_if) == (rule, text, None)

    def test_take_a_trailing_skip_check_on_unread_mail(self) -> None:
        parsed = parse_schedule_words(
            "every day at 9 summarise mail from Dana only if there's unread mail from "
            "dana@example.com",
            THURSDAY_7AM,
            TZ,
        )
        assert (parsed.rule, parsed.text) == (Daily("09:00"), "summarise mail from Dana")
        assert parsed.skip_if == SkipCheck(sender="dana@example.com")

        parsed = parse_schedule_words(
            "every day at 9 invoices only if unread mail matching invoice", THURSDAY_7AM, TZ
        )
        assert (parsed.text, parsed.skip_if) == ("invoices", SkipCheck(matching="invoice"))

    @pytest.mark.parametrize(
        ("words", "error"),
        [
            ("every 8:00 something", "Couldn't tell when to run it."),
            ("whenever summarise", "Couldn't tell when to run it."),
            ("every day at 25:00 something", "Couldn't tell when to run it."),
            ("every day at 13pm something", "Couldn't tell when to run it."),
            ("every funday at 9 something", "Couldn't tell when to run it."),
            ("every day at 9", "Say what qbot should do, after when"),
        ],
    )
    def test_refuses(self, words: str, error: str) -> None:
        with pytest.raises(ScheduleError, match=error):
            parse_schedule_words(words, THURSDAY_7AM, TZ)

    def test_say_how_to_write_one_when_they_cant_tell_when(self) -> None:
        with pytest.raises(ScheduleError) as refused:
            parse_schedule_words("whenever", THURSDAY_7AM, TZ)
        assert str(refused.value) == (
            "Couldn't tell when to run it. Say it like `schedule every monday 8:00 …`, "
            "`schedule every day at 9 …`, `schedule tomorrow at 9 …` or "
            "`schedule every month on the 1st at 9:00 …`."
        )
