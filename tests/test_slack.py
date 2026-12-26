"""qbot's Slack app, on a fake Slack: who it answers, Tasks and Conversations in threads, live
progress, chat commands with their buttons, and Approve/Reject. The agent runs in-process on
scripted models; the real app (Tasks, the Inbox, Lists, to-dos) is behind it."""

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel

import support.approval_area
from qbot.agent.protocol import TaskRequest
from qbot.db import Database
from qbot.gateway.tools import discover_tools
from qbot.inbox.store import EditView, ProposalView
from qbot.settings import Settings
from qbot.slack import render
from qbot.slack.rich_text import rich_text_plain
from qbot.slack.service import SlackService
from qbot.surfaces.owners import SIX_DIGITS, OneTimeCode
from qbot.tasks.external_reads import PROPOSED_AFTER
from qbot.tasks.runner import InProcessAgentRunner
from qbot.tasks.service import TaskView
from support.agents import TalkingModels
from support.approval_area.demo_reply.gateway_tools import REPLIES
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.deciding import approve_waiting
from support.fake_github import FakeGitHub
from support.fake_slack import BOT_USER, OWNER, STRANGER, FakeSlack, Sent, click, dm, mention, pick
from support.fakes import MemorySecretStore
from support.proposing_model import proposing, reply_call
from support.question_scripts import ASK, question_model
from support.rule_scripts import AFTER_READING, PROPOSE, rule_model, rule_tools
from support.skill_model import answers, drafting_model
from support.waiting import until

FARES = "Check TLV–BKK fares for June"

CODE = "482913"


class SlackApp:
    """The app with a Slack surface on a fake Slack."""

    def __init__(self, client: TestClient, clock: FakeClock) -> None:
        self.client = client
        self.clock = clock
        app = client.app
        assert isinstance(app, FastAPI)
        self.app = app
        self.slack = FakeSlack()
        self.service: SlackService = app.state.slack
        self.service.claims = OneTimeCode(SIX_DIGITS, clock, new_code=lambda: CODE)
        self.claims = self.service.claims
        self.surface = self.service.attach(self.slack)

    def send(self, event: dict[str, Any], bot_user_id: str | None = None) -> None:
        self.client.portal.call(self.surface.on_event, event, bot_user_id)  # pyright: ignore[reportOptionalMemberAccess]

    def press(self, payload: dict[str, Any]) -> None:
        self.client.portal.call(self.surface.on_block_actions, payload)  # pyright: ignore[reportOptionalMemberAccess]

    def claim(self) -> None:
        self.claims.start()
        self.send(dm(f"claim {CODE}", "0.1"))

    def until(self, check: Callable[[], Any], what: str = "it") -> Any:
        return until(check, what, seen=self.slack.words)

    def message(self, starting: str) -> Sent:
        return self.until(
            lambda: next((m for m in self.slack.messages if m.words.startswith(starting)), None),
            repr(starting),
        )


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def slack_app(
    settings: Settings, clock: FakeClock, models: TalkingModels, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


class TestOnlyTheOwner:
    def test_before_anyone_claims_qbot_it_answers_no_one(self, slack_app: SlackApp) -> None:
        slack_app.send(dm("what's on today?", "1.0"))
        assert slack_app.slack.words() == [
            "qbot doesn't know who its owner is yet, so it answers no one here. Open qbot's "
            "Settings → Slack, start a claim, then DM me the code it shows."
        ]

    def test_the_owner_claims_qbot_with_the_code_in_a_dm(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        assert slack_app.slack.words() == [
            "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
        ]
        assert slack_app.surface.claim_refusal is None

    def test_a_wrong_code_is_refused_and_the_code_works_once(self, slack_app: SlackApp) -> None:
        slack_app.claims.start()
        slack_app.send(dm("claim 000000", "1.0", user=STRANGER))
        slack_app.send(dm(f"claim {CODE}", "2.0"))
        slack_app.send(dm(f"claim {CODE}", "3.0", user=STRANGER))
        refused = (
            "That claim didn't work. To claim qbot, start a claim in qbot's Settings → Slack, "
            "then DM me the one-time code it shows."
        )
        claimed = "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
        assert slack_app.slack.words() == [refused, claimed, refused]
        assert slack_app.surface.claim_refusal == (
            "A claim code reached the bot, but no claim was running. Start one here first: "
            "restarting qbot cancels a claim."
        )

    def test_a_code_said_in_a_channel_is_void(self, slack_app: SlackApp) -> None:
        slack_app.claims.start()
        slack_app.send(mention(f"claim {CODE}", "1.0"))
        slack_app.send(dm(f"claim {CODE}", "2.0"))
        assert slack_app.slack.words()[1].startswith("That claim didn't work.")
        assert slack_app.claims.pending() is None

    def test_anyone_else_is_told_only_the_owner_can_ask_and_nothing_runs(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "1.0", user=STRANGER))
        slack_app.send(mention("todo buy milk", "2.0", user=STRANGER))
        assert slack_app.slack.words()[1:] == [
            "Only qbot's owner can ask qbot.",
            "Only qbot's owner can ask qbot.",
        ]
        assert models.seen == []


class TestTasks:
    def test_a_dm_asks_qbot_and_the_answer_comes_in_its_thread(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "5.0"))
        answer = slack_app.message("Answer to what's on today?")
        assert (answer.channel, answer.thread_ts) == (f"D{OWNER}", "5.0")
        assert answer.words == "Answer to what's on today?"
        [working] = slack_app.until(lambda: slack_app.slack.deleted, "the progress message to go")
        assert working.words == "Asked qbot. It's working on it."
        assert working.thread_ts == "5.0"
        assert slack_app.slack.in_thread(f"D{OWNER}", "5.0") == [answer]

    def test_a_progress_message_slack_wont_delete_says_how_it_ended(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.slack.refuse_deletes = "cant_delete_message"
        slack_app.send(dm("what's on today?", "5.0"))
        slack_app.message("Answer to what's on today?")
        assert slack_app.message("Done in").thread_ts == "5.0"

    def test_in_an_open_thread_slacks_own_status_says_qbot_is_working(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("first", "5.0"))
        slack_app.message("Answer to first")
        assert slack_app.slack.statuses == []
        held = models.hold("second")
        slack_app.send(dm("second", "6.0", thread_ts="5.0"))
        thread = (f"D{OWNER}", "5.0")
        slack_app.until(
            lambda: slack_app.slack.statuses == [(thread, "is working on it…")], "the status"
        )
        assert not any("working on it" in words for words in slack_app.slack.words())
        held.set()
        slack_app.message("Answer to second")
        slack_app.until(lambda: slack_app.slack.statuses[-1] == (thread, ""), "it to be cleared")

    @pytest.mark.parametrize("in_thread", [True, False])
    def test_an_answer_slack_wont_take_is_said_to_be_in_qbots_chat(
        self, slack_app: SlackApp, in_thread: bool
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("first", "5.0"))
        slack_app.message("Answer to first")
        slack_app.slack.refuse_words = "Answer to second"
        slack_app.send(dm("second", "6.0", thread_ts="5.0" if in_thread else None))
        said = slack_app.message(
            "Done in 0s. Slack didn't take the answer: it's in qbot's own chat."
        )
        assert said.thread_ts == ("5.0" if in_thread else "6.0")

    def test_a_status_slack_refuses_is_said_in_a_message(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("first", "5.0"))
        slack_app.message("Answer to first")
        slack_app.slack.refuse_status = "access_denied"
        held = models.hold("second")
        slack_app.send(dm("second", "6.0", thread_ts="5.0"))
        slack_app.message("Asked qbot. It's working on it.")
        held.set()
        slack_app.message("Answer to second")
        slack_app.until(lambda: len(slack_app.slack.deleted) == 2, "the progress message to go")

    def test_a_video_the_answer_links_to_gets_slacks_player_and_nothing_else_does(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(
            dm("play https://youtu.be/jVBlkOF8sHk?t=42 or https://evil.example/?d=notes", "5.0")
        )

        video = slack_app.message("https://www.youtube.com/watch?v=")
        answer = slack_app.message("Answer to play")
        assert (video.text, video.previews, video.blocks) == (
            "https://www.youtube.com/watch?v=jVBlkOF8sHk",
            True,
            None,
        )
        assert (video.channel, video.thread_ts) == (answer.channel, answer.thread_ts)
        assert slack_app.slack.messages.index(answer) < slack_app.slack.messages.index(video)
        assert [m.text for m in slack_app.slack.messages if m.previews] == [video.text]

    def test_a_message_slack_delivers_twice_asks_qbot_once(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("Okay, thanks", "5.0"))
        slack_app.message("Answer to Okay, thanks")
        slack_app.send(dm("Okay, thanks", "5.0"))
        slack_app.send(dm("Okay, thanks", "6.0"))

        slack_app.until(lambda: len(models.seen) == 2, "the second message")
        time.sleep(0.2)
        assert [text for text, _ in models.seen] == ["Okay, thanks", "Okay, thanks"]
        tasks = slack_app.client.get("/api/tasks").json()
        assert [t["text"] for t in tasks].count("Okay, thanks") == 2

    def test_a_message_naming_a_model_runs_on_it_and_the_agent_never_sees_the_prefix(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("haiku: what's on today?", "5.0"))
        slack_app.message("Answer to what's on today?")
        [task] = [t for t in slack_app.client.get("/api/tasks").json() if t["status"] == "done"]
        assert task["text"] == "what's on today?"
        assert task["model"] == "Haiku 5.5"

    def test_a_reply_in_the_thread_continues_its_conversation(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "5.0"))
        slack_app.message("Answer to what's on today?")
        slack_app.send(dm("and tomorrow?", "6.0", thread_ts="5.0"))
        slack_app.message("Answer to and tomorrow?")
        assert "Answer to what's on today?" in models.sent("and tomorrow?")
        slack_app.send(dm("something new", "7.0"))
        slack_app.message("Answer to something new")
        assert "Answer to what's on today?" not in models.sent("something new")

    def test_a_message_while_its_conversation_works_waits_its_turn(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        held = models.hold("slow one")
        slack_app.send(dm("slow one", "5.0"))
        slack_app.message("Asked qbot. It's working on it.")
        slack_app.send(dm("next one", "6.0", thread_ts="5.0"))
        queued = slack_app.message("Queued: I'll take this once I've answered the last one.")
        held.set()
        slack_app.message("Answer to next one")
        slack_app.until(lambda: queued in slack_app.slack.deleted, "the queued message to go")

    def test_a_dm_that_mentions_qbot_is_answered_once(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        event = dm(f"<@{BOT_USER}> what's on today?", "5.0")
        # Slack's docs say a DM comes as a message alone; if a mention ever comes too, it is one.
        slack_app.send(event, bot_user_id=BOT_USER)
        slack_app.send({**event, "type": "app_mention"}, bot_user_id=BOT_USER)

        slack_app.message("Answer to what's on today?")
        assert [text for text, _ in models.seen] == ["what's on today?"]

    @pytest.mark.parametrize("kind", ["message", "app_mention"])
    def test_a_command_in_a_dm_that_mentions_qbot_is_answered_there(
        self, slack_app: SlackApp, kind: str
    ) -> None:
        slack_app.claim()
        event = {**dm(f"<@{BOT_USER}> todos", "5.0"), "type": kind}
        slack_app.send(event, bot_user_id=BOT_USER)

        replies = slack_app.slack.in_thread(f"D{OWNER}", "5.0")
        assert [m.words for m in replies] == [
            'No open to-dos. Send "todo" and what to do to add one.'
        ]

    @pytest.mark.parametrize("event", [dm(f"<@{BOT_USER}>", "5.0"), mention("", "5.0")])
    def test_a_mention_with_nothing_else_is_answered_and_starts_no_task(
        self, slack_app: SlackApp, event: dict[str, Any]
    ) -> None:
        slack_app.claim()
        slack_app.send(event, bot_user_id=BOT_USER)

        replies = slack_app.slack.in_thread(event["channel"], "5.0")
        assert [m.words for m in replies] == ["Your message had no words. What can I do for you?"]
        assert slack_app.client.get("/api/tasks").json() == []

    def test_only_qbots_own_mention_is_taken_off_a_message(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm(f"<@{BOT_USER}> who is <@UDANA>?", "5.0"), bot_user_id=BOT_USER)
        slack_app.send(mention("who is <@UDANA>?", "6.0"), bot_user_id=BOT_USER)

        slack_app.until(lambda: len(models.seen) == 2, "both")
        assert [text for text, _ in models.seen] == ["who is <@UDANA>?"] * 2

    def test_a_reply_in_the_thread_of_a_deleted_conversation_starts_a_new_one(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "5.0"))
        slack_app.message("Answer to what's on today?")
        [conversation] = slack_app.client.get("/api/conversations").json()["conversations"]
        deleted = slack_app.until(
            lambda: slack_app.client.delete(f"/api/conversations/{conversation['id']}")
        )
        assert deleted.status_code == 204

        slack_app.send(dm("and tomorrow?", "6.0", thread_ts="5.0"))

        slack_app.message("Answer to and tomorrow?")
        assert not any("what's on today?" in words for words in models.sent("and tomorrow?"))

    def test_a_mention_in_a_channel_is_answered_in_its_thread(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(mention("what's on today?", "8.0"))
        answer = slack_app.message("Answer to what's on today?")
        assert (answer.channel, answer.thread_ts) == ("CTEAM", "8.0")

    def test_other_channel_messages_and_bots_are_not_for_qbot(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send({**dm("hi", "8.0"), "channel": "CTEAM", "channel_type": "channel"})
        slack_app.send({**dm("hi", "9.0"), "bot_id": "B1"})
        slack_app.send({**dm("hi", "9.5"), "subtype": "message_changed"})
        time.sleep(0.2)
        assert len(slack_app.slack.messages) == 1
        assert models.seen == []

    def test_a_table_slack_refuses_is_sent_as_monospace_columns(self, slack_app: SlackApp) -> None:
        slack_app.slack.refuse_tables = True
        slack_app.claim()
        slack_app.send(dm("prices\n| a | b |\n|---|---|\n| 1 | 2 |", "5.0"))
        answer = slack_app.message("Answer to prices")
        assert [block["type"] for block in answer.blocks or []] == ["rich_text"] * 2
        assert answer.words == "Answer to prices\na  b\n-  -\n1  2"

    def test_a_message_slack_wont_take_is_skipped_not_retried(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.slack.refuse = "msg_too_long"
        slack_app.send(dm("first", "5.0"))
        slack_app.until(
            lambda: any("Answer to first" in text for text in slack_app.slack.refused),
            "the answer Slack won't take",
        )
        slack_app.slack.refuse = None
        slack_app.client.portal.call(slack_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]
        slack_app.send(dm("second", "6.0"))
        slack_app.message("Answer to second")
        assert not any("Answer to first" in words for words in slack_app.slack.words())

    def test_the_answer_is_block_kit_with_its_table_and_the_apps_lines(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("prices\n| a | b |\n|---|---|\n| 1 | <2> |", "5.0"))
        answer = slack_app.message("Answer to prices")
        # The model and the cost are in qbot's own chat, and Slack names who wrote it.
        assert [block["type"] for block in answer.blocks or []] == ["rich_text", "table"]
        assert answer.text == "Answer to prices\n| a | b |\n|---|---|\n| 1 | &lt;2&gt; |"


class SteppedRunner:
    """An agent that writes its lines one at a time, each once the test lets it (`next()`),
    moving the app's clock on by `every` first."""

    def __init__(self, clock: FakeClock, lines: list[dict[str, Any]], every: timedelta) -> None:
        self.clock = clock
        self.lines = lines
        self.every = every
        self.go = threading.Semaphore(0)

    def next(self) -> None:
        self.go.release()

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        for line in self.lines:
            while not self.go.acquire(blocking=False):
                await asyncio.sleep(0.01)
            self.clock.advance(self.every)
            yield json.dumps(line)


def test_progress_edits_the_working_message_at_most_every_10_seconds(
    settings: Settings, clock: FakeClock
) -> None:
    runner = SteppedRunner(
        clock,
        [
            {"type": "step", "tool": "write_todos"},
            {
                "type": "plan",
                "items": [
                    {"text": "Look", "status": "completed"},
                    {"text": "Tell", "status": "pending"},
                ],
            },
            {"type": "step", "tool": "task"},
            {"type": "answer", "text": "All done."},
        ],
        every=timedelta(seconds=6),
    )
    with local_client(settings, clock=clock, agent_runner=lambda gateway: runner) as client:
        slack_app = SlackApp(client, clock)
        slack_app.claim()
        slack_app.send(dm("plan my day", "5.0"))
        working = slack_app.message("Asked qbot. It's working on it.")
        runner.next()  # 6s: too soon to edit
        time.sleep(0.2)
        assert working.edits == []
        runner.next()  # 12s: the Plan
        slack_app.until(lambda: working.edits, "an edit")
        assert working.edits == ["Working (12s): Updating its Plan · 1 of 2 done"]
        runner.next()  # 18s: too soon again
        time.sleep(0.2)
        assert len(working.edits) == 1
        runner.next()  # 24s: the answer
        slack_app.message("All done.")
        slack_app.until(lambda: working in slack_app.slack.deleted, "it to go")
        client.portal.call(slack_app.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


@pytest.fixture
def proposing_app(
    settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    SENT.clear()
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing()),
        gateway_tools=discover_tools(support.approval_area),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]
    SENT.clear()


@pytest.fixture
def rule_app(
    settings: Settings,
    clock: FakeClock,
    authenticator: SoftAuthenticator,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SlackApp]:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, rule_model()),
        gateway_tools=rule_tools(),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


# --- Charts (qbot#86) ---

CHART = {
    "title": "NVDA over the past year",
    "kind": "line",
    "unit": "$",
    "labels": ["Jan", "Jun", "Dec"],
    "series": [{"name": "NVDA", "values": [191.13, 200.09, 138.57]}],
    "source": "Yahoo Finance",
}


@pytest.fixture
def chart_app(
    settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    call = {"name": "show_chart", "args": CHART, "id": "chart-1"}
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing(call)),
        gateway_tools=discover_tools(),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


class TestCharts:
    def test_a_chart_the_task_drew_is_posted_as_a_picture_under_its_answer(
        self, chart_app: SlackApp
    ) -> None:
        chart_app.send(dm("nvidia 1 year", "5.0"))

        [image] = chart_app.until(lambda: chart_app.slack.images, "the chart")
        answer = chart_app.message("Approved:")
        assert (image.channel, image.thread_ts) == (f"D{OWNER}", "5.0")
        assert image.title == "NVDA over the past year"
        assert image.alt == (
            "Line chart, NVDA over the past year: NVDA from $191.13 (Jan) to $138.57 (Dec)."
        )
        assert image.png.startswith(b"\x89PNG")
        assert "Chart: NVDA over the past year" in answer.words
        assert chart_app.surface.charts_problem is None

    def test_without_files_write_the_answer_still_comes_and_settings_say_why(
        self, chart_app: SlackApp
    ) -> None:
        chart_app.slack.refuse_uploads = "missing_scope"
        chart_app.send(dm("nvidia 1 year", "5.0"))

        answer = chart_app.message("Approved:")
        chart_app.until(lambda: chart_app.surface.charts_problem, "the problem")
        assert "Chart: NVDA over the past year" in answer.words
        assert chart_app.slack.images == []
        view = chart_app.client.get("/api/slack").json()
        assert view["chartsProblem"] == chart_app.surface.charts_problem
        assert "files:write" in view["chartsProblem"]


class TestProposedSchedulesAndWatches:
    def test_one_from_a_task_that_read_external_content_says_so(self, rule_app: SlackApp) -> None:
        rule_app.send(dm(f"{AFTER_READING} schedule tomorrow at 5:00 remind me to check in", "5.0"))

        proposal = rule_app.message("Schedule: once, on 2026-12-20 at 05:00")
        assert proposal.words.startswith(
            f"Schedule: once, on 2026-12-20 at 05:00: remind me to check in\n{PROPOSED_AFTER}\n"
        )
        assert "It answers on Slack." in proposal.words

    def test_a_watch_from_an_external_task_says_so(self, rule_app: SlackApp) -> None:
        words = "watch mail from:dana@x.com then summarise it and tell me"
        rule_app.send(dm(f"{AFTER_READING} {words}", "5.0"))

        proposal = rule_app.message("Watch: mail from:dana@x.com")
        assert f"\n{PROPOSED_AFTER}\n" in proposal.words
        assert f"\n{words}\n" in proposal.words
        assert "Then: ask qbot: summarise it and tell me" in proposal.words

    def test_one_from_a_task_that_read_nothing_external_doesnt(self, rule_app: SlackApp) -> None:
        rule_app.send(dm(f"{PROPOSE} schedule every day at 9 summarise my mail", "5.0"))

        proposal = rule_app.message("Schedule: every day at 09:00")
        assert PROPOSED_AFTER not in proposal.words
        rule_app.press(click(proposal, "Approve"))
        rule_app.until(lambda: rule_app.client.get("/api/schedules").json()["schedules"])
        [schedule] = rule_app.client.get("/api/schedules").json()["schedules"]
        assert schedule["answersOn"] == "slack"
        # Asked in a DM: its runs arrive at the DM's top level, as the Owner's own would.
        with Database(rule_app.app.state.settings.db_path).read() as db:
            (thread,) = db.execute("SELECT thread FROM schedules").fetchone()
        assert thread == f'slack:{{"channel":"D{OWNER}"}}'


class TestProposals:
    def test_a_page_made_schedules_run_asks_in_the_owners_dm(
        self, proposing_app: SlackApp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        made = proposing_app.client.post(
            "/api/schedules",
            json={"text": "tell Dana I'm late", "rule": {"kind": "daily", "time": "10:00"}},
        )
        assert made.status_code == 201, made.text
        proposing_app.clock.advance(timedelta(hours=1, minutes=1))
        proposing_app.client.portal.call(proposing_app.app.state.timer.tick)  # pyright: ignore[reportOptionalMemberAccess]

        proposal = proposing_app.message("Message: Send a message to Dana")
        assert (proposal.channel, proposal.thread_ts) == (f"D{OWNER}", None)
        proposing_app.press(click(proposal, "Approve"))
        proposing_app.message("Approved: Sent to Dana.")
        assert SENT == ["Dana: Running late."]

    def test_a_schedules_run_still_asking_when_the_next_starts_loses_its_buttons(
        self, proposing_app: SlackApp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        proposing_app.send(dm("schedule every day at 10:00 tell Dana I'm late", "1.0"))
        approve_waiting(proposing_app.client)

        def tick(by: timedelta) -> None:
            proposing_app.clock.advance(by)
            proposing_app.client.portal.call(proposing_app.app.state.timer.tick)  # pyright: ignore[reportOptionalMemberAccess]

        def asked() -> list[Sent]:
            return [m for m in proposing_app.slack.messages if "Message: Send" in m.words]

        tick(timedelta(hours=1, minutes=1))
        first = proposing_app.until(lambda: asked(), "the first run's Proposal")[0]
        tick(timedelta(days=1))
        proposing_app.until(lambda: len(asked()) == 2, "the next run's Proposal")
        proposing_app.until(lambda: first.buttons() == [], "the first one's buttons to go")
        assert first.words == "Rejected · Message: Send a message to Dana"
        proposing_app.message("qbot couldn't do that: Schedule #1's next run started while")
        assert asked()[1].buttons() != []
        assert SENT == []

    def test_a_proposal_waits_with_approve_and_reject_and_approve_runs_it(
        self, proposing_app: SlackApp
    ) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        assert proposal.words == "Message: Send a message to Dana\nRunning late."
        assert proposal.text == "Waiting for your approval: Message: Send a message to Dana"
        assert proposal.thread_ts == "5.0"
        assert [b["text"]["text"] for b in proposal.buttons()] == ["Approve", "Reject"]
        working = proposing_app.slack.messages[1]
        proposing_app.until(lambda: working.edits, "an edit")
        assert working.edits[-1] == "Waiting for your approval"
        proposing_app.press(click(proposal, "Approve"))
        answer = proposing_app.message("Approved: Sent to Dana.")
        assert answer.words.endswith("Sent 1 message to Dana.")
        assert SENT == ["Dana: Running late."]
        assert proposal.buttons() == []
        assert proposal.words == "Approved · Message: Send a message to Dana"

    def test_reject_tells_the_model_and_nothing_is_sent(self, proposing_app: SlackApp) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposing_app.press(click(proposal, "Reject"))
        proposing_app.message("Rejected:")
        assert SENT == []
        assert proposal.words == "Rejected · Message: Send a message to Dana"

    def test_a_decision_in_the_inbox_changes_the_slack_message(
        self, proposing_app: SlackApp
    ) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposal_id = proposal.button("Approve")["value"]
        response = proposing_app.client.post(f"/api/inbox/{proposal_id}/approve")
        assert response.status_code == 200, response.text
        proposing_app.client.portal.call(proposing_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]
        proposing_app.until(lambda: proposal.buttons() == [], "the buttons to go")
        assert proposal.words == "Approved · Message: Send a message to Dana"
        proposing_app.press(click_value(proposal, "proposal_approve", proposal_id))
        assert proposing_app.slack.messages[-1].words.startswith(
            "Couldn't do that: That Proposal was already approved."
        )

    def test_only_the_owner_decides(self, proposing_app: SlackApp) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposing_app.press(click(proposal, "Approve", user=STRANGER))
        assert proposing_app.slack.messages[-1].words == "Only qbot's owner can ask qbot."
        assert proposal.buttons() != []
        assert SENT == []


@pytest.fixture
def replying_app(
    settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    REPLIES.clear()
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing(reply_call())),
        gateway_tools=discover_tools(support.approval_area),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]
    REPLIES.clear()


class TestEditableProposals:
    """A kind with an editable field and a second approve button (qbot#55): Slack shows the
    agent's text as it is and both buttons; either decides it as the web Inbox would."""

    def test_both_buttons_show_and_the_second_decides_it(self, replying_app: SlackApp) -> None:
        replying_app.send(dm("reply to Dana", "5.0"))
        proposal = replying_app.message("Reply: Reply to Dana")
        assert proposal.words == (
            "Reply: Reply to Dana\nTo: Dana\nMessage:\nRunning late, start without me."
        )
        assert [b["text"]["text"] for b in proposal.buttons()] == [
            "Send",
            "Save as draft",
            "Edit…",
            "Reject",
        ]

        replying_app.press(click(proposal, "Save as draft"))

        replying_app.message("Approved: Saved a draft of the reply to Dana")
        assert [(r.choice, r.text) for r in REPLIES] == [
            ("second", "Running late, start without me.")
        ]
        assert proposal.buttons() == []
        assert proposal.words == "Approved (Save as draft) · Reply: Reply to Dana"
        [shown] = replying_app.client.get("/api/inbox").json()["proposals"]
        assert (shown["status"], shown["choice"]) == ("approved", "second")

    def test_edit_opens_it_in_the_web_inbox_and_decides_nothing(
        self, replying_app: SlackApp, settings: Settings
    ) -> None:
        replying_app.send(dm("reply to Dana", "5.0"))
        proposal = replying_app.message("Reply: Reply to Dana")
        proposal_id = proposal.button("Send")["value"]

        edit = proposal.button("Edit…")

        assert edit["url"] == f"{settings.origin}/inbox/{proposal_id}"
        # Slack still sends the click of a link button: it is acknowledged, and changes nothing.
        posted = len(replying_app.slack.messages)
        replying_app.press(click(proposal, "Edit…"))
        assert len(replying_app.slack.messages) == posted
        assert [b["text"]["text"] for b in proposal.buttons()][:2] == ["Send", "Save as draft"]
        [shown] = replying_app.client.get("/api/inbox").json()["proposals"]
        assert shown["status"] == "waiting"
        assert REPLIES == []

    def test_one_edited_in_the_web_inbox_is_one_line_here(self, replying_app: SlackApp) -> None:
        replying_app.send(dm("reply to Dana", "5.0"))
        proposal = replying_app.message("Reply: Reply to Dana")
        proposal_id = proposal.button("Send")["value"]

        approved = replying_app.client.post(
            f"/api/inbox/{proposal_id}/approve", json={"text": "Late! Go ahead."}
        )
        assert approved.status_code == 200, approved.text
        replying_app.client.portal.call(replying_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]

        replying_app.until(lambda: proposal.buttons() == [], "the buttons to go")
        assert proposal.words == "Approved (Send) · Reply: Reply to Dana"
        replying_app.message("Approved: Sent the reply to Dana: Late! Go ahead.")
        replying_app.press(click_value(proposal, "proposal_second", proposal_id))
        assert replying_app.slack.messages[-1].words.startswith(
            "Couldn't do that: That Proposal was already approved."
        )


def click_value(sent: Sent, action_id: str, value: str) -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": OWNER},
        "channel": {"id": sent.channel},
        "message": {"ts": sent.ts},
        "actions": [{"action_id": action_id, "value": value}],
    }


class TestSchedulesMadeOnThePage:
    def test_answer_on_the_web_until_slack_is_claimed(self, slack_app: SlackApp) -> None:
        listed = slack_app.client.get("/api/schedules").json()
        assert (listed["surfaces"], listed["defaultAnswersOn"]) == ([], "web")
        fields = {"text": "check fares", "rule": {"kind": "daily", "time": "06:00"}}
        refused = slack_app.client.post("/api/schedules", json={**fields, "answersOn": "slack"})
        assert refused.status_code == 400
        assert refused.json()["detail"] == (
            "Slack isn't set up for you yet: connect it and claim it in Settings → Slack."
        )
        made = slack_app.client.post("/api/schedules", json=fields)
        assert made.json()["answersOn"] == "web"

        slack_app.claim()
        kept = slack_app.client.put("/api/schedules/1", json=fields)
        assert kept.json()["answersOn"] == "web"
        moved = slack_app.client.put("/api/schedules/1", json={**fields, "answersOn": "slack"})
        assert moved.json()["answersOn"] == "slack"

    def test_one_asked_for_in_a_channel_thread_keeps_its_thread_when_edited(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(mention("schedule every day at 6:00 check fares", "3.0"))
        approve_waiting(slack_app.client)
        fields = {"text": "check fares daily", "rule": {"kind": "daily", "time": "07:00"}}
        edited = slack_app.client.put("/api/schedules/1", json={**fields, "answersOn": "slack"})
        assert edited.status_code == 200, edited.text
        with slack_app.app.state.database.connect() as db:
            thread = db.execute("SELECT thread FROM schedules WHERE number = 1").fetchone()[0]
        assert json.loads(thread.removeprefix("slack:")) == {"channel": "CTEAM", "thread_ts": "3.0"}


class TestCommands:
    def test_todo_adds_one_and_todos_lists_them_with_their_buttons(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("todo pay rent tomorrow", "1.0"))
        slack_app.send(dm("todo call <mom>", "2.0"))
        slack_app.send(dm("todos", "3.0"))
        added, also, listed = slack_app.slack.messages[1:]
        assert added.words == "Added to-do #1: pay rent (due 2026-12-20)"
        assert also.text == "Added to-do #2: call &lt;mom&gt;"
        assert listed.words == "*To-dos* (2 open)\n#1 pay rent (due 2026-12-20)\n#2 call <mom>"
        # One line each, with a menu beside it.
        assert listed.buttons() == []
        assert listed.blocks is not None
        assert [block["type"] for block in listed.blocks] == ["section"] * 3
        assert [
            [option["text"]["text"] for option in block["accessory"]["options"]]
            for block in listed.blocks[1:]
        ] == [["Done", "Tomorrow", "Next week"]] * 2
        assert models.seen == []

    def test_a_todos_menu_changes_it(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("todo pay rent", "1.0"))
        slack_app.send(dm("Todo", "2.0"))  # On its own it is `todos`.
        listed = slack_app.slack.messages[-1]
        slack_app.press(pick(listed, 0, "Next week"))
        assert slack_app.slack.messages[-1].words == "Snoozed until 2026-12-21: pay rent"
        slack_app.press(pick(listed, 0, "Done"))
        assert slack_app.slack.messages[-1].words == "Done: pay rent"
        slack_app.send(dm("todos", "3.0"))
        assert slack_app.slack.messages[-1].words == (
            'No open to-dos. Send "todo" and what to do to add one.'
        )

    def test_a_todos_button_on_a_message_from_before_the_menu_still_works(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("todo pay rent", "1.0"))
        slack_app.send(dm("todos", "2.0"))
        listed = slack_app.slack.messages[-1]
        assert listed.blocks is not None
        todo_id = listed.blocks[1]["block_id"].removeprefix("todo:")
        slack_app.press(click_value(listed, "todo_done", todo_id))
        assert slack_app.slack.messages[-1].words == "Done: pay rent"
        slack_app.press(click_value(listed, "todo_menu", f"delete:{todo_id}"))
        assert slack_app.slack.messages[-1].words == (
            "Couldn't do that: That button isn't one of qbot's."
        )

    def test_a_list_shows_with_tick_buttons_and_a_tick_changes_it_in_place(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("list groceries: milk, eggs", "1.0"))
        assert slack_app.slack.messages[-1].words == "groceries: added 2 (2 open)"
        slack_app.send(dm("list groceries", "2.0"))
        shown = slack_app.slack.messages[-1]
        assert shown.words == "groceries (2 open)\n☐ milk\n☐ eggs"
        slack_app.press(click(shown, "☐ eggs"))
        assert shown.words == "groceries (1 open)\n☐ milk\n☑ eggs"
        assert [b["text"]["text"] for b in shown.buttons()] == ["☐ milk", "☑ eggs"]

    def test_a_list_command_about_one_item_is_answered_in_words(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("list groceries: milk, eggs", "1.0"))
        slack_app.send(dm("list phones: kobi: 054, bub: 1234", "2.0"))
        for at, (said, reply) in enumerate(
            [
                ("list groceries remove eggs", "groceries: removed eggs (1 open)"),
                ("list groceries remove bread", 'groceries has no "bread".'),
                ("list phones bub", "bub: 1234"),
                ("list phones dana", 'phones has no key "dana".'),
            ],
            start=3,
        ):
            slack_app.send(dm(said, f"{at}.0"))
            answered = slack_app.slack.messages[-1]
            assert (answered.words, answered.buttons()) == (reply, [])

    def test_list_delete_asks_first(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("list groceries: milk", "1.0"))
        slack_app.send(dm("list delete groceries", "2.0"))
        asked = slack_app.slack.messages[-1]
        assert asked.words == "Delete groceries and its 1 item?"
        slack_app.press(click(asked, "Keep"))
        assert asked.words == "Kept groceries."
        slack_app.send(dm("list delete groceries", "3.0"))
        slack_app.press(click(slack_app.slack.messages[-1], "Delete"))
        assert slack_app.slack.messages[-1].words == "Deleted groceries."
        slack_app.send(dm("lists", "4.0"))
        assert slack_app.slack.messages[-1].words == (
            'No lists yet. Send "list groceries: milk, eggs" to start one.'
        )

    def test_note_saves_a_note_and_starts_no_task(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("note Dentist on Friday\nbring the forms", "1.0"))
        assert slack_app.slack.messages[-1].words == "Saved note: Dentist on Friday"
        slack_app.send(dm("note", "2.0"))
        assert slack_app.slack.messages[-1].words.startswith("Saved note: Note from Slack, ")
        notes = slack_app.client.get("/api/notes").json()
        assert "Dentist on Friday" in [n["title"] for n in notes["notes"]]
        assert models.seen == []

    def test_facts_are_remembered_and_listed(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("remember I live in Tel Aviv", "1.0"))
        slack_app.send(dm("facts", "2.0"))
        assert slack_app.slack.words()[1].startswith("Remembered")
        assert "I live in Tel Aviv" in slack_app.slack.words()[2]

    def test_asked_in_a_channel_a_commands_reply_goes_to_the_owners_dm(
        self, slack_app: SlackApp
    ) -> None:
        slack_app.claim()
        slack_app.send(mention("todo pay rent", "1.0"))
        dm_reply, note = slack_app.slack.messages[1:]
        assert (dm_reply.channel, dm_reply.thread_ts) == (f"D{OWNER}", None)
        assert dm_reply.words == "Added to-do #1: pay rent"
        assert (note.channel, note.thread_ts) == ("CTEAM", "1.0")
        assert note.words == (
            "I've sent you that in a DM: what qbot keeps for you is for your eyes only."
        )

    def test_a_refused_command_says_why(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("list nosuch", "1.0"))
        assert slack_app.slack.messages[-1].words == (
            'There\'s no list named nosuch. Send "lists" to see yours.'
        )
        slack_app.send(dm("schedule pause 9", "2.0"))
        assert slack_app.slack.messages[-1].words == "There is no such schedule."


class SkillModels:
    """Drafting Tasks draft a Skill; the rest answer "Answer to <text>"."""

    def __call__(self, request: TaskRequest) -> BaseChatModel:
        return drafting_model(request) or answers(request)


@pytest.fixture
def skills_app(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SlackApp]:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, SkillModels()),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


def _tick(app: SlackApp, by: timedelta) -> None:
    app.clock.advance(by)
    app.client.portal.call(app.app.state.timer.tick)  # pyright: ignore[reportOptionalMemberAccess]


class TestSchedulesAndSkills:
    def test_a_schedule_asked_for_in_a_dm_answers_its_runs_there(
        self, skills_app: SlackApp
    ) -> None:
        skills_app.send(dm("schedule every day at 6:00 check fares", "1.0"))
        assert skills_app.slack.messages[-2].words == (
            "Schedule #1 waits for your approval in the Inbox: every day at 06:00 (UTC)."
        )
        approve_waiting(skills_app.client)

        _tick(skills_app, timedelta(hours=1))
        run = skills_app.message("Answer to check fares")
        assert (run.channel, run.thread_ts) == (f"D{OWNER}", None)

        skills_app.send(dm("and for July?", "9.0", thread_ts=run.ts))
        follow_up = skills_app.message("Answer to and for July?")
        assert follow_up.thread_ts == run.ts

    def test_a_schedule_made_on_the_page_answers_in_the_owners_dm(
        self, skills_app: SlackApp
    ) -> None:
        listed = skills_app.client.get("/api/schedules").json()
        assert (listed["surfaces"], listed["defaultAnswersOn"]) == (["slack"], "slack")
        fields = {"text": "check fares", "rule": {"kind": "daily", "time": "06:00"}}
        made = skills_app.client.post("/api/schedules", json=fields)
        assert made.status_code == 201, made.text
        assert (made.json()["answersOn"], made.json()["answersWhere"]) == (
            "slack",
            "answers on Slack",
        )

        _tick(skills_app, timedelta(hours=1))
        run = skills_app.message("Answer to check fares")
        assert (run.channel, run.thread_ts) == (f"D{OWNER}", None)
        skills_app.send(dm("and for July?", "9.0", thread_ts=run.ts))
        follow_up = skills_app.message("Answer to and for July?")
        assert follow_up.thread_ts == run.ts

    def test_a_schedule_switched_to_slack_brings_only_the_runs_from_then_on(
        self, skills_app: SlackApp
    ) -> None:
        fields = {"text": "check fares", "rule": {"kind": "daily", "time": "06:00"}}
        made = skills_app.client.post("/api/schedules", json={**fields, "answersOn": "web"})
        assert made.json()["answersWhere"] == "answers on the web only"
        _tick(skills_app, timedelta(hours=1))
        skills_app.until(
            lambda: any(t["status"] == "done" for t in skills_app.client.get("/api/tasks").json()),
            "the first run",
        )

        skills_app.clock.advance(timedelta(minutes=5))
        moved = skills_app.client.put("/api/schedules/1", json={**fields, "answersOn": "slack"})
        assert moved.status_code == 200, moved.text
        skills_app.client.portal.call(skills_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]
        assert not any(m.words.startswith("Answer") for m in skills_app.slack.messages)

        _tick(skills_app, timedelta(days=1, minutes=-5))
        skills_app.message("Answer to check fares")
        answers = [m for m in skills_app.slack.messages if m.words.startswith("Answer")]
        assert len(answers) == 1

    def test_save_as_skill_in_an_answers_thread_drafts_it_for_approval(
        self, skills_app: SlackApp
    ) -> None:
        skills_app.send(dm(FARES, "1.0"))
        skills_app.message(f"Answer to {FARES}")
        skills_app.send(dm("save as skill flight-check", "2.0", thread_ts="1.0"))
        proposal = skills_app.message("Skill: Add the Skill flight-check")
        assert proposal.thread_ts == "1.0"
        skills_app.press(click(proposal, "Save skill"))
        skills_app.message("Approved: ")
        skills = skills_app.client.get("/api/skills").json()["skills"]
        assert [s["name"] for s in skills] == ["flight-check"]

    def test_save_as_skill_with_no_answer_says_where_to_say_it(self, skills_app: SlackApp) -> None:
        skills_app.send(dm("save as skill", "1.0"))
        assert skills_app.slack.messages[-1].text == (
            "There's no answer of qbot's here to save as a Skill. Say `save as skill` (or "
            "`save as skill &lt;name&gt;`) in the thread of the answer you want to save."
        )

    def test_the_5th_run_of_a_schedule_offers_to_save_it_as_a_skill(
        self, skills_app: SlackApp
    ) -> None:
        skills_app.send(dm(f"schedule every day at 6:00 {FARES}", "1.0"))
        approve_waiting(skills_app.client)

        def answers() -> int:
            return sum(m.words.startswith("Answer") for m in skills_app.slack.messages)

        for day in range(5):
            _tick(skills_app, timedelta(hours=1) if day == 0 else timedelta(days=1))
            runs = day + 1
            skills_app.until(lambda: answers() >= runs, f"run {runs}")  # noqa: B023
        offer = skills_app.message("Save this schedule's request as a Skill?")
        fifth = [m for m in skills_app.slack.messages if m.words.startswith("Answer")][-1]
        assert offer.thread_ts == fifth.ts
        skills_app.press(click(offer, "Draft it"))
        assert offer.words == "Drafting a Skill from schedule #1's request."
        skills_app.message("Skill: Add the Skill check-tlv-bkk-fares")


class TestWhatIsAskedForInChatIsDecidedThere:
    @pytest.mark.parametrize(
        ("words", "heading", "page"),
        [
            ("schedule every day at 6:00 check fares", "Schedule: Schedule #1", "schedules"),
            ("watch github mention then tell me", "Watch: Watch #1", "watches"),
        ],
    )
    @pytest.mark.parametrize("button", ["Approve", "Reject"])
    def test_in_a_dm(
        self, skills_app: SlackApp, words: str, heading: str, page: str, button: str
    ) -> None:
        skills_app.send(dm(words, "1.0"))
        proposal = skills_app.message(heading)
        lines = proposal.words.splitlines()  # Each on its own line, as it was written.
        assert {"schedules": "It answers on Slack.", "watches": "Then: tell me"}[page] in lines
        reply = skills_app.slack.messages[-2]
        assert (proposal.channel, proposal.thread_ts) == (reply.channel, reply.thread_ts)

        skills_app.press(click(proposal, button))

        assert proposal.buttons() == []
        left = skills_app.client.get(f"/api/{page}").json()[page]
        assert [each["status"] for each in left] == (["active"] if button == "Approve" else [])

    @pytest.mark.parametrize("from_before", [False, True])
    def test_one_asked_for_in_a_channel_is_shown_in_the_owners_dm_and_runs_in_the_channel(
        self, skills_app: SlackApp, from_before: bool
    ) -> None:
        skills_app.send(mention("schedule every day at 6:00 check fares", "3.0"))
        if from_before:  # As if asked for before a Schedule was a Proposal.
            with skills_app.app.state.database.connect() as db:
                db.execute("DELETE FROM app_proposals")
                db.execute("DELETE FROM surface_messages")
            skills_app.slack.messages.clear()
            _tick(skills_app, timedelta(0))
            skills_app.client.portal.call(skills_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]
        proposal = skills_app.message("Schedule: Schedule #1")
        assert (proposal.channel, proposal.thread_ts) == (f"D{OWNER}", None)
        skills_app.press(click(proposal, "Approve"))

        _tick(skills_app, timedelta(hours=1))
        run = skills_app.message("Answer to check fares")
        assert (run.channel, run.thread_ts) == ("CTEAM", "3.0")

    def test_one_off_whose_time_passed_says_so_and_keeps_its_buttons(
        self, skills_app: SlackApp
    ) -> None:
        skills_app.send(dm("schedule tomorrow at 6:00 check fares", "1.0"))
        proposal = skills_app.message("Schedule: Schedule #1")
        skills_app.clock.advance(timedelta(days=3))

        skills_app.press(click(proposal, "Approve"))

        assert "Its time has already passed. Reject it" in skills_app.slack.messages[-1].words
        assert proposal.buttons() != []


class TestWatchesOnSlack:
    def test_a_watch_asked_for_in_a_dm_tells_there_in_plain_text(
        self, settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
        github = FakeGitHub()
        github.notifications = []
        secrets = MemorySecretStore()
        secrets.write("github-notifications-token", "".join(["ghp_", "PLANTEDnotifications0"]))
        clock = FakeClock()
        with local_client(
            settings,
            clock=clock,
            secret_store=secrets,
            github_transport=github.transport(),
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, TalkingModels()),
        ) as client:
            register_owner(client, authenticator)
            app = SlackApp(client, clock)
            app.claim()
            app.send(dm("watch github mention then tell me", "1.0"))
            assert app.slack.messages[-2].words == (
                "Watch #1 waits for your approval in the Inbox: GitHub mention."
            )
            [proposal] = client.get("/api/inbox").json()["proposals"]
            assert client.post(f"/api/inbox/{proposal['id']}/approve").status_code == 200
            _tick(app, timedelta(0))
            github.notifications = [
                (
                    "8",
                    "mention",
                    "o/w",
                    12,
                    "issue",
                    "[Pay](https://x.example)",
                    "2026-12-19T09:10Z",
                )
            ]
            _tick(app, timedelta(minutes=30))
            _tick(app, timedelta(seconds=10))

            notice = app.message("Watch 'GitHub mention'")
            assert notice.channel == f"D{OWNER}"
            assert notice.words == "Watch 'GitHub mention': [Pay](https://x.example) from o/w"
            [block] = notice.blocks or []
            [section] = block["elements"]
            assert [each["type"] for each in section["elements"]] == ["text"]  # No link in it.
            client.portal.call(app.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


def test_a_proposal_too_long_to_show_whole_gets_no_approve_button() -> None:
    """The Owner never approves what they couldn't read: past Slack's blocks, only a link to the
    web Inbox, as Telegram does."""
    lines = "\n".join("x" * 2800 for _ in range(50))
    proposal = ProposalView(
        id="d" * 32,
        kind="reply",
        kindLabel="Reply",
        approveLabel="Send",
        secondLabel="Save as draft",
        edit=EditView(label="Body", agentText=lines, maxLength=200_000, ownerText=None),
        title="Reply to Dana",
        detail="To: Dana",
        status="waiting",
        createdAt="2026-12-01T10:00:00+00:00",
        decidedAt=None,
        taskId="t1",
        taskText="reply to Dana",
        conversationId=None,
    )

    text, blocks = render.proposal(proposal, "http://localhost:3100")

    assert len(blocks) <= 50
    assert text == "Waiting for your approval in qbot's Inbox: Reply: Reply to Dana"
    [actions] = [b for b in blocks if b["type"] == "actions"]
    assert [(b["text"]["text"], b.get("url")) for b in actions["elements"]] == [
        ("Open in the Inbox", f"http://localhost:3100/inbox/{'d' * 32}")
    ]
    assert render.TOO_LONG_HERE in json.dumps(blocks)
    # A short one keeps its buttons.
    short = proposal.model_copy(
        update={"edit": EditView(label="Body", agentText="Ok.", maxLength=200, ownerText=None)}
    )
    [short_actions] = [b for b in render.proposal(short, "")[1] if b["type"] == "actions"]
    assert [b["text"]["text"] for b in short_actions["elements"]] == [
        "Send",
        "Save as draft",
        "Edit…",
        "Reject",
    ]
    # A Reply in Hebrew reads right to left; the detail the Owner approves has nothing added.
    hebrew = short.model_copy(
        update={
            "detail": "אל: דנה",
            "edit": EditView(label="Body", agentText="תשע בערב.", maxLength=200, ownerText=None),
        }
    )
    shown = [rich_text_plain(b) for b in render.proposal(hebrew, "")[1] if b["type"] == "rich_text"]
    assert shown[1:] == ["אל: דנה", "\u200f\u2067Body:\u2069\n\u200f\u2067תשע בערב.\u2069"]


def test_a_hebrew_answer_reads_from_the_right() -> None:
    task = TaskView(
        id="t",
        conversationId=None,
        text="מתי הרכבת?",
        status="done",
        notice=None,
        startedAt="2026-12-24T15:00:00+00:00",
        endedAt="2026-12-24T15:00:05+00:00",
        answer="הרכבת הבאה ב-18:22.",
        failure=None,
        steps=[],
        stepCount=0,
        plan=[],
        lines=[],
        model=None,
        cost=None,
    )

    def opening(view: TaskView) -> list[str]:
        [block, *_] = render.answer(view)[1]
        return [leaf["text"] for leaf in block["elements"][0]["elements"]]

    assert opening(task) == ["\u200f\u2067הרכבת הבאה ב-18:22.\u2069"]
    english = task.model_copy(update={"answer": "The next train is at 18:22."})
    assert opening(english) == ["The next train is at 18:22."]

    empty = task.model_copy(update={"answer": "  ", "lines": ["Added 1 to-do."]})
    assert render.answer(empty)[0] == "qbot finished, but wrote no answer.\n_Added 1 to-do._"


@pytest.fixture
def asking_app(
    settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, question_model()),
        gateway_tools=rule_tools(),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


class TestQuestions:
    """qbot asks a question mid-Task (qbot#116) in its thread: a button or a reply answers it."""

    HOTEL = f"{ASK} Which hotel? | Sea View | Old Town"

    def test_a_suggested_answers_button_answers_it(self, asking_app: SlackApp) -> None:
        asking_app.send(dm(self.HOTEL, "5.0"))
        question = asking_app.message("Question: Which hotel?")
        assert question.thread_ts == "5.0"
        assert question.text == "qbot asks: Which hotel?"
        assert question.words == ("Question: Which hotel?\nReply in this thread with your answer.")
        assert [b["text"]["text"] for b in question.buttons()] == ["Sea View", "Old Town", "Skip"]

        asking_app.press(click(question, "Old Town"))

        asking_app.message("Approved: The Owner answered: Old Town")
        assert question.buttons() == []
        assert question.words == "Question: Which hotel?\nAnswered: Old Town"

    def test_a_reply_in_the_thread_answers_it_and_a_new_message_doesnt(
        self, asking_app: SlackApp
    ) -> None:
        asking_app.send(dm(self.HOTEL, "5.0"))
        question = asking_app.message("Question: Which hotel?")

        asking_app.send(dm("what's on today?", "6.0"))
        asking_app.message("Done: what's on today?")
        assert question.buttons() != []

        asking_app.send(dm("the cheaper one", "7.0", thread_ts="5.0"))
        asking_app.message("Approved: The Owner answered: the cheaper one")
        assert question.words == "Question: Which hotel?\nAnswered: the cheaper one"

    def test_skip_carries_on(self, asking_app: SlackApp) -> None:
        asking_app.send(dm(self.HOTEL, "5.0"))
        question = asking_app.message("Question: Which hotel?")

        asking_app.press(click(question, "Skip"))

        asking_app.message("Rejected:")
        assert question.words == "Question: Which hotel?\nSkipped"
