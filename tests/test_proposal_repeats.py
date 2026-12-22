"""No repeated proposals of a Schedule or a Watch (qbot#62): one identical to a waiting Proposal
isn't opened again, one the Owner rejected is refused for 30 days, and a Task opens at most 3.
"Identical" is what the words were read as, not their spelling. The clock is fake."""

from collections.abc import Iterator
from datetime import timedelta

import pytest

from qbot.inbox.repeats import TOO_MANY
from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.rule_app import RuleApp, rule_app
from support.rule_scripts import PROPOSE

DAY = timedelta(days=1)
MAIL = "schedule every day at 9 summarise my mail"
REVIEWS = "watch github review_requested owner/repo then tell me"
WAITS = "The same {} already waits for the Owner's approval in the Inbox"


@pytest.fixture
def qbot(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[RuleApp]:
    with rule_app(settings, authenticator, monkeypatch) as app:
        yield app


@pytest.mark.parametrize(
    ("first", "again", "kind"),
    [
        (MAIL, "schedule daily 9:00, Summarise  my mail", "Schedule"),
        (REVIEWS, 'watch "Reviews" github review_requested Owner/Repo then notify me', "Watch"),
    ],
)
def test_one_identical_to_a_waiting_proposal_isnt_opened_and_the_agent_is_told(
    qbot: RuleApp, first: str, again: str, kind: str
) -> None:
    qbot.ask(f"{PROPOSE} {first}")

    # The same rule in other words, from another Task.
    task = qbot.ask(f"{PROPOSE} {again}")

    assert task["status"] == "done"
    assert WAITS.format(kind) in task["answer"]
    assert len(qbot.waiting()) == 1


def test_identical_twice_in_one_call_opens_one(qbot: RuleApp) -> None:
    task = qbot.ask(f"{PROPOSE} {MAIL} || {MAIL}")

    assert task["status"] == "waiting"
    assert len(qbot.waiting()) == 1


def test_a_different_one_is_opened_beside_a_waiting_one(qbot: RuleApp) -> None:
    qbot.ask(f"{PROPOSE} {MAIL}")

    qbot.ask(f"{PROPOSE} schedule every day at 10 summarise my mail")
    qbot.ask(f"{PROPOSE} watch github review_requested owner/other then tell me")

    assert len(qbot.waiting()) == 3


def test_a_tomorrow_waiting_since_yesterday_is_the_same_as_today(qbot: RuleApp) -> None:
    qbot.ask(f"{PROPOSE} schedule tomorrow at 9:00 remind me to pack")
    qbot.clock.advance(DAY)

    task = qbot.ask(f"{PROPOSE} schedule today at 9:00 remind me to pack")

    assert WAITS.format("Schedule") in task["answer"]


@pytest.mark.parametrize(("words", "kind"), [(MAIL, "Schedule"), (REVIEWS, "Watch")])
def test_one_the_owner_rejected_is_refused_for_30_days_and_accepted_after(
    qbot: RuleApp, words: str, kind: str
) -> None:
    first = qbot.ask(f"{PROPOSE} {words}")
    qbot.decide(qbot.waiting()[0], "reject")
    qbot.settled(first["id"])

    qbot.clock.advance(30 * DAY - timedelta(minutes=1))
    qbot.sign_in()
    refused = qbot.ask(f"{PROPOSE} {words}")
    assert (
        f"The Owner rejected the same {kind} on 2026-12-03, so it can't be proposed again "
        "before 2027-01-02. Don't propose it."
    ) in refused["answer"]
    assert qbot.waiting() == []

    qbot.clock.advance(timedelta(minutes=2))
    accepted = qbot.ask(f"{PROPOSE} {words}")
    assert accepted["status"] == "waiting"
    assert len(qbot.waiting()) == 1


def test_a_rejected_one_doesnt_block_a_different_one(qbot: RuleApp) -> None:
    first = qbot.ask(f"{PROPOSE} {MAIL}")
    qbot.decide(qbot.waiting()[0], "reject")
    qbot.settled(first["id"])

    task = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my calendar")

    assert task["status"] == "waiting"


def test_the_fourth_in_one_task_is_refused_counting_schedules_and_watches_together(
    qbot: RuleApp,
) -> None:
    task = qbot.ask(
        f"{PROPOSE} {MAIL} || {REVIEWS} || schedule every monday 8:00 plan my week || "
        "watch calendar interview then tell me"
    )

    assert task["status"] == "waiting"
    titles = sorted(p["title"] for p in qbot.waiting())
    assert len(titles) == 3
    assert not any("interview" in t for t in titles)
    for proposal in qbot.waiting():
        qbot.decide(proposal, "approve")
    done = qbot.settled(task["id"])
    assert TOO_MANY in done["answer"]
    assert len(qbot.schedules()) == 2
    assert len(qbot.watches()) == 1


def test_an_approved_one_isnt_proposed_again_while_it_exists(qbot: RuleApp) -> None:
    first = qbot.ask(f"{PROPOSE} {MAIL}")
    qbot.decide(qbot.waiting()[0], "approve")
    qbot.settled(first["id"])

    again = qbot.ask(f"{PROPOSE} {MAIL}")
    assert "That's already schedule #1 (active): don't propose it." in again["answer"]
    other = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my calendar")
    assert other["status"] == "waiting"

    assert qbot.client.delete("/api/schedules/1").status_code == 204
    assert qbot.ask(f"{PROPOSE} {MAIL}")["status"] == "waiting"


def test_a_run_replaced_by_the_next_doesnt_count_as_the_owners_rejection(
    qbot: RuleApp,
) -> None:
    """A Schedule's next run ends the run still waiting and rejects what it asked (qbot#44): the
    Owner didn't reject it, so the next run may ask again."""
    made = qbot.client.post(
        "/api/schedules",
        json={
            "text": f"{PROPOSE} schedule on 2026-12-24 at 9:00 remind me to pack",
            "rule": {"kind": "daily", "time": "08:00"},
        },
    )
    assert made.status_code == 201, made.text

    qbot.tick(2 * timedelta(hours=1))
    [first] = qbot.until(qbot.waiting)
    qbot.tick(DAY)

    [second] = qbot.until(lambda: [p for p in qbot.waiting() if p["id"] != first["id"]])
    assert second["id"] != first["id"]
    assert second["taskId"] != first["taskId"]
