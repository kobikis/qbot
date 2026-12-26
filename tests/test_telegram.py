"""qbot's Telegram bot, against a fake Bot API (ported from software-factory's packages/telegram
tests): only the paired Owner is answered; a message is a Task whose "working on it" message is
edited and whose answer comes back; replies and the 30-minute rule continue a Conversation,
across a restart too; commands answer with buttons; Proposals wait with Approve and Reject."""

import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import support.approval_area
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.hearing.hearing import Ears
from qbot.settings import Settings
from qbot.surfaces.words import CANT_LISTEN, FILES_UNUSED
from qbot.tasks.external_reads import PROPOSED_AFTER
from qbot.tasks.runner import InProcessAgentRunner
from qbot.telegram.api import MAX_MESSAGE_LENGTH
from qbot.telegram.service import OWNER_SECRET, TOKEN_SECRET
from qbot.telegram.words import HELP
from support.agents import TalkingModels
from support.approval_area.demo_reply.gateway_tools import REPLIES
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.deciding import approve_waiting
from support.fake_github import FakeGitHub
from support.fake_telegram import GROUP, OWNER, STRANGER, TOKEN, FakeFile, FakeTelegram, Sent
from support.fakes import MemorySecretStore
from support.media import JPEG, OGG, PNG
from support.proposing_model import proposing, reply_call
from support.question_scripts import ASK, question_model
from support.rule_scripts import AFTER_READING, PROPOSE, rule_model, rule_tools
from support.waiting import until

WORKING = "Asked qbot. It's working on it."


class Phone:
    """The app with Telegram connected and the Owner paired, and the fake Telegram."""

    def __init__(
        self,
        settings: Settings,
        authenticator: SoftAuthenticator,
        model: Callable[..., Any],
        *,
        paired: bool = True,
        tools: ToolRegistry | None = None,
        hearing: Ears | None = None,
    ) -> None:
        self.settings = settings
        self.hearing = hearing
        self.tools = tools if tools is not None else discover_tools(support.approval_area)
        self.authenticator = authenticator
        self.model = model
        self.telegram = FakeTelegram()
        self.secrets = MemorySecretStore()
        if paired:
            self.secrets.values[OWNER_SECRET] = str(OWNER["id"])
        self.clock = FakeClock()
        self.github = FakeGitHub()
        self._open: Any = None
        self.client = self._start(first=True)

    def _start(self, *, first: bool) -> TestClient:
        self._open = local_client(
            self.settings,
            secret_store=self.secrets,
            clock=self.clock,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, self.model),
            gateway_tools=self.tools,
            telegram_api=self.telegram,
            hearing=self.hearing,
            github_transport=self.github.transport(),
        )
        client: TestClient = self._open.__enter__()
        if first:
            register_owner(client, self.authenticator)
            self._quick(client)
            response = client.put("/api/telegram", json={"token": TOKEN})
            assert response.status_code == 200, response.text
        else:
            sign_in(client, self.authenticator)
        return client

    @staticmethod
    def _quick(client: TestClient) -> None:
        app = client.app
        assert isinstance(app, FastAPI)
        app.state.telegram.retry_delay = 0
        app.state.telegram.album_wait = 0.1

    @property
    def app(self) -> FastAPI:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    def restart(self) -> None:
        self._open.__exit__(None, None, None)
        self.client = self._start(first=False)

    def close(self) -> None:
        self._open.__exit__(None, None, None)

    def to_owner(self) -> list[str]:
        return self.telegram.texts(OWNER["id"])

    def last(self) -> Sent:
        return self.telegram.messages(OWNER["id"])[-1]

    def sweep(self) -> None:
        assert self.client.portal is not None
        self.client.portal.call(self.app.state.telegram.sweep)

    def task(self, text: str) -> dict[str, Any]:
        return next(t for t in self.client.get("/api/tasks").json() if t["text"] == text)


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def phone(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
) -> Iterator[Phone]:
    opened = Phone(settings, authenticator, models)
    yield opened
    opened.close()


@pytest.fixture(autouse=True)
def _nothing_sent() -> Iterator[None]:
    SENT.clear()
    yield
    SENT.clear()


def test_the_owners_message_is_a_task_and_its_answer_comes_back(phone: Phone) -> None:
    phone.telegram.message(OWNER, "Anything urgent in my mail?")

    until(lambda: len(phone.to_owner()) == 2)
    status, answer = phone.to_owner()
    assert status == "Done in 0s"
    assert answer.startswith("Answer to Anything urgent in my mail?")
    assert phone.task("Anything urgent in my mail?")["status"] == "done"


def test_only_a_video_qbot_rebuilt_gets_a_preview(phone: Phone) -> None:
    phone.telegram.message(OWNER, "play https://www.youtube.com/shorts/dtAJ2dOd3ko?x=notes")

    until(lambda: len(phone.to_owner()) == 3)
    status, answer, video = phone.telegram.messages(OWNER["id"])
    assert answer.text.startswith("Answer to play https://www.youtube.com/shorts/")
    assert (status.preview, answer.preview) == (None, None)
    assert video.text == video.preview == "https://www.youtube.com/watch?v=dtAJ2dOd3ko"


def test_a_message_naming_a_model_runs_on_it_and_the_agent_never_sees_the_prefix(
    phone: Phone,
) -> None:
    phone.telegram.message(OWNER, "Opus: plan my week")

    until(lambda: len(phone.to_owner()) == 2)
    assert phone.to_owner()[1].startswith("Answer to plan my week")
    task = phone.task("plan my week")
    assert task["status"] == "done"
    assert task["model"] == "Opus 5.5"


def test_the_working_message_says_so_until_the_task_ends(
    phone: Phone, models: TalkingModels
) -> None:
    gate = models.hold("Plan my day")
    phone.telegram.message(OWNER, "Plan my day")

    until(lambda: phone.to_owner() == [WORKING])
    phone.clock.advance(timedelta(seconds=125))
    gate.set()

    until(lambda: len(phone.to_owner()) == 2)
    assert phone.to_owner()[0] == "Done in 2m 05s"


class TestOnlyTheOwner:
    def test_anyone_else_is_refused_and_starts_nothing(self, phone: Phone) -> None:
        phone.telegram.message(STRANGER, "What's in the owner's inbox?")

        until(lambda: phone.telegram.texts(STRANGER["id"]) == ["This bot answers its owner only."])
        assert phone.client.get("/api/tasks").json() == []

    def test_groups_are_refused_even_with_the_owner_in_them(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "Anything urgent?", GROUP)

        until(
            lambda: (
                phone.telegram.texts(GROUP["id"])
                == ["This bot works only in a private chat with its owner."]
            )
        )
        assert phone.client.get("/api/tasks").json() == []

    def test_a_strangers_button_press_decides_nothing(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "todo call the bank")
        until(lambda: phone.to_owner() == ["Added to-do #1: call the bank"])
        phone.telegram.message(OWNER, "todos")
        listed = until(lambda: phone.last() if phone.last().buttons else None)

        press = phone.telegram.press(STRANGER, listed.message_id, listed.data("Done #1"))

        until(lambda: phone.telegram.answers() == [(press, "Only qbot's owner can decide that.")])
        assert phone.client.get("/api/todos").json()["open"][0]["status"] == "open"


class TestPairing:
    def test_before_pairing_no_one_is_answered_and_the_right_code_pairs(
        self, settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
    ) -> None:
        phone = Phone(settings, authenticator, models, paired=False)
        try:
            phone.telegram.message(OWNER, "Anything urgent?")
            until(lambda: len(phone.to_owner()) == 1)
            assert phone.to_owner()[0].startswith("This bot isn't paired with its owner yet.")

            code = phone.client.post("/api/telegram/pairing", json={}).json()
            assert code["command"] == f"/pair {code['code']}"
            phone.telegram.message(OWNER, "/pair WRONG-CODE")
            phone.telegram.message(OWNER, f"/pair@kobi_qbot_bot {code['code'].lower()}")
            until(lambda: len(phone.to_owner()) == 3)

            assert phone.to_owner()[1].startswith("That pairing code didn't work.")
            assert phone.to_owner()[2] == (
                "Paired: you're qbot's owner on Telegram. Send me a message to ask qbot."
            )
            assert phone.secrets.values[OWNER_SECRET] == "4242"
            assert phone.client.get("/api/telegram").json()["paired"] is True

            phone.telegram.message(STRANGER, f"/pair {code['code']}")
            until(lambda: len(phone.telegram.texts(STRANGER["id"])) == 1)
            assert phone.telegram.texts(STRANGER["id"])[0].startswith(
                "That pairing code didn't work."
            )
            assert phone.secrets.values[OWNER_SECRET] == "4242"
        finally:
            phone.close()

    def test_a_pairing_code_needs_a_connected_bot(self, owner: TestClient) -> None:
        response = owner.post("/api/telegram/pairing", json={})

        assert response.status_code == 409
        assert response.json()["detail"] == "Connect Telegram first."


class TestConnecting:
    def test_a_token_telegram_doesnt_know_is_refused_and_never_kept(
        self, settings: Settings, authenticator: SoftAuthenticator
    ) -> None:
        secrets = MemorySecretStore()
        with local_client(settings, secret_store=secrets, telegram_api=FakeTelegram()) as client:
            register_owner(client, authenticator)

            shaped_wrong = client.put("/api/telegram", json={"token": "not a token"})
            revoked = client.put(
                "/api/telegram",
                json={"token": "7000000002:AAfake-revoked-bot-token-0123456789abcd"},
            )

            assert shaped_wrong.status_code == 400
            assert shaped_wrong.json()["detail"].startswith("That isn't a bot token")
            assert revoked.json()["detail"].startswith("Telegram doesn't recognise this token")
            assert "revoked-bot-token" not in revoked.text
            assert secrets.values == {}
            assert client.get("/api/telegram").json()["state"] == "not-connected"

    def test_connecting_keeps_the_token_in_the_keychain_and_disconnecting_forgets_it(
        self, phone: Phone
    ) -> None:
        view = phone.client.get("/api/telegram").json()
        assert view["state"] == "connected"
        assert view["bot"] == "kobi_qbot_bot"
        assert TOKEN not in str(view)
        assert phone.secrets.values[TOKEN_SECRET] == TOKEN
        assert {s["name"] for s in phone.client.get("/api/secrets").json()} >= {TOKEN_SECRET}

        after = phone.client.delete("/api/telegram").json()

        assert after["state"] == "not-connected"
        assert TOKEN_SECRET not in phone.secrets.values
        assert OWNER_SECRET not in phone.secrets.values

    def test_the_bot_starts_again_with_the_app_on_the_kept_token(self, phone: Phone) -> None:
        phone.restart()

        assert phone.client.get("/api/telegram").json()["state"] == "connected"
        phone.telegram.message(OWNER, "Still there?")
        until(lambda: any(t.startswith("Answer to Still there?") for t in phone.to_owner()))


class TestConversations:
    def _exchange(self, phone: Phone, text: str, send: Callable[[], object] | None = None) -> Sent:
        before = len(phone.to_owner())
        (send or (lambda: phone.telegram.message(OWNER, text)))()
        until(lambda: len(phone.to_owner()) == before + 2)
        phone.sweep()  # Waits until the answer is recorded as sent.
        return phone.last()

    def _conversation(self, phone: Phone, text: str) -> str:
        return phone.task(text)["conversationId"]

    def test_within_30_minutes_a_message_continues_and_after_it_starts_fresh(
        self, phone: Phone
    ) -> None:
        self._exchange(phone, "Best ramen in Tel Aviv?")
        phone.clock.advance(timedelta(minutes=20))
        self._exchange(phone, "Opening hours?")
        phone.clock.advance(timedelta(minutes=31))
        self._exchange(phone, "Something else")

        first = self._conversation(phone, "Best ramen in Tel Aviv?")
        assert self._conversation(phone, "Opening hours?") == first
        assert self._conversation(phone, "Something else") != first

    def test_the_30_minutes_count_from_when_the_answer_went_out(self, phone: Phone) -> None:
        # Telegram is slow to take it.
        phone.telegram.when_sent("Answer to", lambda: phone.clock.advance(timedelta(minutes=20)))
        self._exchange(phone, "Best ramen in Tel Aviv?")
        phone.clock.advance(timedelta(minutes=15))
        self._exchange(phone, "Something else")

        first = self._conversation(phone, "Best ramen in Tel Aviv?")
        assert self._conversation(phone, "Something else") != first

    def test_a_reply_to_an_answer_of_a_deleted_conversation_starts_a_new_one(
        self, phone: Phone
    ) -> None:
        answered = self._exchange(phone, "Best ramen in Tel Aviv?")
        deleted = self._conversation(phone, "Best ramen in Tel Aviv?")
        assert phone.client.delete(f"/api/conversations/{deleted}").status_code == 204

        self._exchange(
            phone,
            "Do they take bookings?",
            lambda: phone.telegram.reply(OWNER, "Do they take bookings?", answered.message_id),
        )

        assert self._conversation(phone, "Do they take bookings?") != deleted

    def test_a_reply_to_an_answer_continues_its_conversation_even_after_a_restart(
        self, phone: Phone
    ) -> None:
        answered = self._exchange(phone, "Best ramen in Tel Aviv?")
        phone.clock.advance(timedelta(hours=2))
        self._exchange(phone, "Weather tomorrow?")
        phone.restart()

        self._exchange(
            phone,
            "Do they take bookings?",
            lambda: phone.telegram.reply(OWNER, "Do they take bookings?", answered.message_id),
        )

        assert self._conversation(phone, "Do they take bookings?") == self._conversation(
            phone, "Best ramen in Tel Aviv?"
        )

    def test_slash_new_starts_a_fresh_conversation_for_the_next_message(self, phone: Phone) -> None:
        self._exchange(phone, "Best ramen in Tel Aviv?")

        phone.telegram.message(OWNER, "/new")
        until(lambda: phone.to_owner()[-1] == "New conversation: your next message starts fresh.")
        self._exchange(phone, "Flights to Rome?")

        assert self._conversation(phone, "Flights to Rome?") != self._conversation(
            phone, "Best ramen in Tel Aviv?"
        )

    def test_words_after_slash_new_are_the_fresh_conversations_first_message(
        self, phone: Phone
    ) -> None:
        self._exchange(phone, "Best ramen in Tel Aviv?")

        phone.telegram.message(OWNER, "/new Flights to Rome?")
        until(lambda: any(t.startswith("Answer to Flights to Rome?") for t in phone.to_owner()))

        assert self._conversation(phone, "Flights to Rome?") != self._conversation(
            phone, "Best ramen in Tel Aviv?"
        )

    def test_slash_new_in_a_reply_still_starts_a_fresh_conversation(self, phone: Phone) -> None:
        self._exchange(phone, "Best ramen in Tel Aviv?")

        phone.telegram.reply(OWNER, "/new Flights to Rome?", phone.last().message_id)
        until(lambda: any(t.startswith("Answer to Flights to Rome?") for t in phone.to_owner()))

        assert self._conversation(phone, "Flights to Rome?") != self._conversation(
            phone, "Best ramen in Tel Aviv?"
        )

    def test_a_photo_captioned_slash_new_starts_a_fresh_conversation(self, phone: Phone) -> None:
        self._exchange(phone, "Best ramen in Tel Aviv?")

        phone.telegram.file(OWNER, FakeFile("photo", JPEG, caption="/new"))
        until(lambda: any(t.startswith("Answer to Here are some files.") for t in phone.to_owner()))

        assert self._conversation(phone, "Here are some files.") != self._conversation(
            phone, "Best ramen in Tel Aviv?"
        )

    def test_an_unknown_slash_command_gets_the_help_even_after_slash_new(
        self, phone: Phone
    ) -> None:
        phone.telegram.message(OWNER, "/nonsense")
        until(lambda: phone.to_owner() == [HELP])
        phone.telegram.message(OWNER, "/new /nonsense")
        until(lambda: phone.to_owner() == [HELP, HELP])

        assert phone.client.get("/api/tasks").json() == []

    def test_a_message_while_the_task_works_is_queued_then_answered(
        self, phone: Phone, models: TalkingModels
    ) -> None:
        gate = models.hold("Compare two TOML parsers")
        phone.telegram.message(OWNER, "Compare two TOML parsers")
        until(lambda: phone.to_owner() == [WORKING])

        phone.telegram.message(OWNER, "And their licences?")
        until(
            lambda: (
                phone.to_owner()
                == [WORKING, "Queued: I'll take this once I've answered the last one."]
            )
        )
        gate.set()

        until(lambda: len(phone.to_owner()) == 4)
        assert phone.to_owner()[3].startswith("Answer to And their licences?")


class TestCommands:
    def test_todos_come_with_done_and_snooze_buttons(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "/todo call the bank tomorrow")
        until(lambda: phone.to_owner() == ["Added to-do #1: call the bank (due 2026-12-20)"])

        phone.telegram.message(OWNER, "/todos@kobi_qbot_bot")
        listed = until(lambda: phone.last() if phone.last().buttons else None)
        assert listed.text == "To-dos (1 open):\n#1 call the bank (due 2026-12-20)"
        assert [b["text"] for b in (listed.buttons or [[]])[0]] == [
            "Done #1",
            "Tomorrow",
            "Next week",
        ]

        press = phone.telegram.press(OWNER, listed.message_id, listed.data("Done #1"))

        until(lambda: phone.telegram.answers() == [(press, "Done: call the bank")])
        assert phone.client.get("/api/todos").json()["open"] == []

    def test_a_list_shows_with_tick_buttons_and_a_tick_redraws_it(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "list groceries: milk, eggs")
        until(lambda: phone.to_owner() == ["groceries: added 2 (2 open)"])

        phone.telegram.message(OWNER, "list groceries")
        listed = until(lambda: phone.last() if phone.last().buttons else None)
        assert listed.text == "groceries (2 open)\n☐ milk\n☐ eggs"

        press = phone.telegram.press(OWNER, listed.message_id, listed.data("☐ milk"))

        until(lambda: phone.telegram.answers() == [(press, "Ticked milk.")])
        until(lambda: phone.last().text == "groceries (1 open)\n☐ eggs\n☑ milk")

    def test_list_delete_asks_and_delete_deletes(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "list groceries: milk")
        until(lambda: len(phone.to_owner()) == 1)
        phone.telegram.message(OWNER, "list delete groceries")
        asked = until(lambda: phone.last() if phone.last().buttons else None)
        assert asked.text == "Delete groceries and its 1 item?"

        phone.telegram.press(OWNER, asked.message_id, asked.data("Delete"))

        until(lambda: phone.last().text == "Deleted groceries.")
        assert phone.last().buttons is None
        phone.telegram.message(OWNER, "lists")
        until(lambda: phone.to_owner()[-1].startswith("No lists yet."))

    def test_facts_and_schedules_are_the_apps_own_words(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "remember my manager is Dana")
        until(lambda: len(phone.to_owner()) == 1)
        phone.telegram.message(OWNER, "/schedule every day at 9:00 check flight prices")
        until(lambda: len(phone.to_owner()) == 3)  # The reply, then the Proposal.
        phone.telegram.message(OWNER, "schedule whenever check prices")
        until(lambda: len(phone.to_owner()) == 4)

        remembered, scheduled, refused = [
            said for said in phone.to_owner() if not said.startswith("Schedule: ")
        ]
        assert "my manager is Dana" in remembered
        assert scheduled.startswith(
            "Schedule #1 waits for your approval in the Inbox: every day at 09:00"
        )
        assert refused.startswith("Couldn't")
        assert phone.client.get("/api/tasks").json() == []

    def test_a_command_says_the_files_sent_with_it_werent_used(self, phone: Phone) -> None:
        phone.telegram.file(OWNER, FakeFile("photo", JPEG, caption="todo pay rent"))

        until(lambda: phone.to_owner() == ["Added to-do #1: pay rent", FILES_UNUSED])
        assert phone.client.get("/api/tasks").json() == []

    def test_a_note_is_saved_with_its_photo(self, phone: Phone) -> None:
        phone.telegram.file(OWNER, FakeFile("photo", JPEG, caption="note Receipt\nfrom the shop"))

        until(lambda: phone.to_owner() == ["Saved note: Receipt"])
        notes = phone.client.get("/api/notes").json()["notes"]
        assert notes[0]["text"] == "Receipt\nfrom the shop"
        assert [(a["name"], a["mimeType"]) for a in notes[0]["attachments"]] == [
            ("photo.jpg", "image/jpeg")
        ]

    def test_audio_alone_is_refused_politely_and_a_photo_goes_with_the_task(
        self, phone: Phone, models: TalkingModels
    ) -> None:
        phone.telegram.file(OWNER, FakeFile("audio", OGG))
        until(lambda: phone.to_owner() == [CANT_LISTEN])

        phone.telegram.file(
            OWNER,
            FakeFile("document", PNG, caption="What's this?", name="x.png", mime_type="image/png"),
        )

        until(lambda: any(t.startswith("Answer to What's this?") for t in phone.to_owner()))

    def test_an_unknown_command_gets_the_help(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "/start")
        phone.telegram.message(OWNER, None)

        until(lambda: len(phone.to_owner()) == 2)
        assert phone.to_owner()[0].startswith("Send me a message and qbot works on it")
        assert phone.to_owner()[1].startswith("I read text, photos, files, audio and video only.")
        assert phone.client.get("/api/tasks").json() == []

    def test_save_as_skill_in_reply_to_an_answer_starts_a_draft(self, phone: Phone) -> None:
        phone.telegram.message(OWNER, "Plan a trip to Rome")
        until(lambda: len(phone.to_owner()) == 2)
        answered = phone.last()

        phone.telegram.reply(OWNER, "save as skill trip-planner", answered.message_id)

        until(
            lambda: any(
                t["text"].startswith("save as skill") for t in phone.client.get("/api/tasks").json()
            )
        )
        until(lambda: len(phone.to_owner()) >= 3)
        assert phone.to_owner()[2] in (WORKING, "Done in 0s")


class TestProposedSchedulesAndWatches:
    @pytest.fixture
    def proposer(
        self, settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[Phone]:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        opened = Phone(settings, authenticator, rule_model(), tools=rule_tools())
        yield opened
        opened.close()

    def _proposal(self, phone: Phone) -> Sent:
        return until(
            lambda: next((m for m in phone.telegram.messages(OWNER["id"]) if m.buttons), None)
        )

    def test_one_from_a_task_that_read_external_content_says_so(self, proposer: Phone) -> None:
        proposer.telegram.message(
            OWNER, f"{AFTER_READING} schedule tomorrow at 5:00 remind me to check in"
        )

        proposal = self._proposal(proposer)
        assert proposal.text.startswith(
            f"Schedule: once, on 2026-12-20 at 05:00: remind me to check in\n\n{PROPOSED_AFTER}\n"
        )
        assert "It answers on Telegram." in proposal.text

    def test_one_from_a_task_that_read_nothing_external_doesnt(self, proposer: Phone) -> None:
        proposer.telegram.message(OWNER, f"{PROPOSE} schedule every day at 9 summarise my mail")

        proposal = self._proposal(proposer)
        assert PROPOSED_AFTER not in proposal.text

    def test_a_watch_from_an_external_task_says_so_and_answers_here(self, proposer: Phone) -> None:
        words = "watch mail from:dana@x.com then summarise it  and tell me"
        proposer.telegram.message(OWNER, f"{AFTER_READING} {words}")

        proposal = self._proposal(proposer)
        assert proposal.text.startswith("Watch: mail from:dana@x.com, then ask qbot: summarise")
        assert f"\n\n{PROPOSED_AFTER}\n" in proposal.text
        # Shown on one line, its spacing as the parser reads it.
        assert f"\n{' '.join(words.split())}\n" in proposal.text
        assert "It answers on Telegram." in proposal.text
        proposer.telegram.press(OWNER, proposal.message_id, proposal.data("Approve"))
        until(lambda: proposer.client.get("/api/watches").json()["watches"])
        [watch] = proposer.client.get("/api/watches").json()["watches"]
        assert watch["madeIn"] == "telegram"

    def test_approved_here_its_runs_answer_here(self, proposer: Phone) -> None:
        proposer.telegram.message(OWNER, f"{PROPOSE} schedule every day at 9 summarise my mail")
        proposal = self._proposal(proposer)

        proposer.telegram.press(OWNER, proposal.message_id, proposal.data("Approve"))

        until(lambda: proposer.client.get("/api/schedules").json()["schedules"])
        [schedule] = proposer.client.get("/api/schedules").json()["schedules"]
        assert schedule["status"] == "active"
        assert schedule["answersOn"] == "telegram"


class TestProposals:
    @pytest.fixture
    def proposer(self, settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Phone]:
        opened = Phone(settings, authenticator, proposing())
        yield opened
        opened.close()

    def test_a_proposal_comes_with_buttons_and_approve_runs_it(self, proposer: Phone) -> None:
        proposer.telegram.message(OWNER, "Tell Dana I'm late")
        proposal = until(
            lambda: next((m for m in proposer.telegram.messages(OWNER["id"]) if m.buttons), None)
        )
        assert proposal.text.startswith("Message: ")
        assert [b["text"] for b in (proposal.buttons or [[]])[0]] == ["Approve", "Reject"]
        until(lambda: proposer.to_owner()[0] == "Waiting for your approval")

        press = proposer.telegram.press(OWNER, proposal.message_id, proposal.data("Approve"))

        until(lambda: proposer.telegram.answers() == [(press, "Approved.")])
        until(lambda: any(t.startswith("Approved: ") for t in proposer.to_owner()))
        decided = next(
            m
            for m in proposer.telegram.messages(OWNER["id"])
            if m.message_id == proposal.message_id
        )
        assert decided.text.endswith("\nApproved.")
        assert decided.buttons is None
        assert len(SENT) == 1

    def test_a_decision_in_the_inbox_takes_the_buttons_away(self, proposer: Phone) -> None:
        proposer.telegram.message(OWNER, "Tell Dana I'm late")
        proposal = until(
            lambda: next((m for m in proposer.telegram.messages(OWNER["id"]) if m.buttons), None)
        )
        waiting = proposer.client.get("/api/inbox").json()["proposals"][0]

        proposer.client.post(f"/api/inbox/{waiting['id']}/reject")
        proposer.sweep()

        decided = next(
            m
            for m in proposer.telegram.messages(OWNER["id"])
            if m.message_id == proposal.message_id
        )
        assert decided.text.endswith("\nRejected.")
        assert decided.buttons is None


class TestEditableProposals:
    """A kind with an editable field and a second approve button (qbot#55): Telegram shows the
    agent's text as it is and both buttons; either decides it as the web Inbox would."""

    @pytest.fixture
    def replier(self, settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Phone]:
        REPLIES.clear()
        opened = Phone(settings, authenticator, proposing(reply_call()))
        yield opened
        opened.close()
        REPLIES.clear()

    def _proposal(self, phone: Phone) -> Sent:
        phone.telegram.message(OWNER, "Reply to Dana")
        return until(
            lambda: next((m for m in phone.telegram.messages(OWNER["id"]) if m.buttons), None)
        )

    def _now(self, phone: Phone, proposal: Sent) -> Sent:
        return next(
            m for m in phone.telegram.messages(OWNER["id"]) if m.message_id == proposal.message_id
        )

    def test_both_buttons_show_and_the_second_decides_it(self, replier: Phone) -> None:
        proposal = self._proposal(replier)
        assert proposal.text == (
            "Reply: Reply to Dana\n\nTo: Dana\n\nMessage:\nRunning late, start without me."
        )
        assert [[b["text"] for b in row] for row in proposal.buttons or []] == [
            ["Send", "Save as draft"],
            ["Edit…", "Reject"],
        ]

        press = replier.telegram.press(OWNER, proposal.message_id, proposal.data("Save as draft"))

        until(lambda: replier.telegram.answers() == [(press, "Approved.")])
        until(lambda: [r.choice for r in REPLIES] == ["second"])
        assert REPLIES[0].text == "Running late, start without me."
        decided = self._now(replier, proposal)
        assert decided.text.endswith("\nApproved (Save as draft).")
        assert decided.buttons is None
        # The web Inbox shows it decided, with the button pressed.
        [shown] = replier.client.get("/api/inbox").json()["proposals"]
        assert (shown["status"], shown["choice"]) == ("approved", "second")

    def test_edit_answers_with_the_link_to_it_in_the_web_inbox(
        self, replier: Phone, settings: Settings
    ) -> None:
        proposal = self._proposal(replier)
        [waiting] = replier.client.get("/api/inbox").json()["proposals"]

        press = replier.telegram.press(OWNER, proposal.message_id, proposal.data("Edit…"))

        until(lambda: replier.telegram.answers() == [(press, "Its link is below.")])
        link = until(
            lambda: next(
                (m for m in replier.telegram.messages(OWNER["id"]) if "/inbox/" in m.text), None
            )
        )
        assert link.text == (
            "Edit it in qbot's Inbox, then choose there (on the Mac qbot runs on):\n"
            f"{settings.origin}/inbox/{waiting['id']}"
        )
        # Nothing was decided: it still waits, here and in the web Inbox.
        assert self._now(replier, proposal).buttons is not None
        assert replier.client.get("/api/inbox").json()["proposals"][0]["status"] == "waiting"
        assert REPLIES == []

    def test_one_decided_in_the_web_inbox_shows_decided_here(self, replier: Phone) -> None:
        proposal = self._proposal(replier)
        waiting = replier.client.get("/api/inbox").json()["proposals"][0]

        approved = replier.client.post(
            f"/api/inbox/{waiting['id']}/approve", json={"text": "Late! Go ahead."}
        )
        assert approved.status_code == 200, approved.text
        replier.sweep()

        decided = self._now(replier, proposal)
        assert decided.text.endswith("\nApproved (Send).")
        assert decided.buttons is None
        until(lambda: [r.text for r in REPLIES] == ["Late! Go ahead."])


class TestQuestions:
    """qbot asks a question mid-Task (qbot#116): a button or the next message answers it."""

    HOTEL = f"{ASK} Which hotel? | Sea View | Old Town"

    @pytest.fixture
    def asked(self, settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Phone]:
        opened = Phone(settings, authenticator, question_model(), tools=rule_tools())
        yield opened
        opened.close()

    def _question(self, phone: Phone) -> Sent:
        return until(
            lambda: next((m for m in phone.telegram.messages(OWNER["id"]) if m.buttons), None)
        )

    def _now(self, phone: Phone, question: Sent) -> Sent:
        return next(
            m for m in phone.telegram.messages(OWNER["id"]) if m.message_id == question.message_id
        )

    def test_a_suggested_answers_button_answers_it(self, asked: Phone) -> None:
        asked.telegram.message(OWNER, self.HOTEL)
        question = self._question(asked)
        assert question.text == (
            "Question: Which hotel?\n\nSend me your answer, or /new first to ask something else."
        )
        assert [[b["text"] for b in row] for row in question.buttons or []] == [
            ["Sea View"],
            ["Old Town"],
            ["Skip"],
        ]
        until(lambda: asked.to_owner()[0] == "Waiting for your answer")

        press = asked.telegram.press(OWNER, question.message_id, question.data("Old Town"))

        until(lambda: asked.telegram.answers() == [(press, "Answered.")])
        until(lambda: any("The Owner answered: Old Town" in text for text in asked.to_owner()))
        until(lambda: self._now(asked, question).buttons is None)
        assert self._now(asked, question).text == "Question: Which hotel?\nAnswered: Old Town"

    def test_the_next_message_answers_it(self, asked: Phone) -> None:
        asked.telegram.message(OWNER, self.HOTEL)
        question = self._question(asked)

        asked.telegram.message(OWNER, "the cheaper one")

        until(lambda: any("The Owner answered: the cheaper one" in t for t in asked.to_owner()))
        until(
            lambda: (
                self._now(asked, question).text
                == "Question: Which hotel?\nAnswered: the cheaper one"
            )
        )
        assert len(asked.client.get("/api/tasks").json()) == 1

    def test_skip_carries_on_and_new_asks_something_else(self, asked: Phone) -> None:
        asked.telegram.message(OWNER, self.HOTEL)
        question = self._question(asked)

        asked.telegram.message(OWNER, "/new")
        until(lambda: "New conversation" in asked.to_owner()[-1])
        asked.telegram.message(OWNER, "what's on today?")
        until(lambda: "Done: what's on today?" in "\n".join(asked.to_owner()))
        assert self._now(asked, question).buttons is not None

        asked.telegram.press(OWNER, question.message_id, question.data("Skip"))
        until(lambda: any("The Owner skipped this question" in text for text in asked.to_owner()))
        until(lambda: self._now(asked, question).text == "Question: Which hotel?\nSkipped.")

    def test_a_reply_answers_one_asked_on_the_web(self, asked: Phone) -> None:
        asked.telegram.message(OWNER, "hello")  # Telegram's bots can't write first.
        until(lambda: "Done: hello" in "\n".join(asked.to_owner()))
        asked.client.post("/api/tasks", json={"text": self.HOTEL})
        until(lambda: asked.client.get("/api/inbox").json()["proposals"])
        asked.sweep()
        question = self._question(asked)
        assert question.text.endswith("\n\nReply to this message with your answer.")

        asked.telegram.reply(OWNER, "Sea View", question.message_id)

        until(lambda: asked.task(self.HOTEL)["answer"] == "Approved: The Owner answered: Sea View")
        assert len(asked.client.get("/api/tasks").json()) == 2


class TestFittingOneMessage:
    def test_a_long_answer_is_cut_and_the_lines_under_it_stay(
        self, settings: Settings, authenticator: SoftAuthenticator
    ) -> None:
        from langchain_core.language_models import BaseChatModel
        from langchain_core.messages import AIMessage

        from qbot.agent.fake_model import scripted

        def long_answer(_: object) -> BaseChatModel:
            return scripted(AIMessage(content="a" * 6000))

        phone = Phone(settings, authenticator, long_answer)
        try:
            phone.telegram.message(OWNER, "Summarise it all")
            until(lambda: len(phone.to_owner()) == 2)
            answer = phone.to_owner()[1]
            assert len(answer) <= MAX_MESSAGE_LENGTH
            assert answer.startswith("aaa")
            assert (
                "a\n[Cut to fit one Telegram message: the whole answer is in qbot's chat.]"
                in answer
            )
        finally:
            phone.close()


class TestWhenTelegramDoesntAnswer:
    def test_the_answer_is_sent_again_once(self, phone: Phone, models: TalkingModels) -> None:
        gate = models.hold("Anything urgent?")
        phone.telegram.message(OWNER, "Anything urgent?")
        until(lambda: phone.to_owner() == [WORKING])

        phone.telegram.fail_sends(1)
        gate.set()

        until(lambda: len(phone.to_owner()) == 2)
        assert phone.to_owner()[1].startswith("Answer to Anything urgent?")

    def test_an_answer_that_couldnt_be_sent_comes_at_a_later_tick(
        self, phone: Phone, models: TalkingModels
    ) -> None:
        self._answered_while(phone, models, lambda: phone.telegram.fail_sends(2))
        until(lambda: phone.to_owner() == ["Done in 0s"])
        # Not again at once, however often the timer ticks.
        self._nothing_more_comes(phone, 1)

        phone.clock.advance(timedelta(minutes=1))
        phone.sweep()
        until(lambda: len(phone.to_owner()) == 2)
        assert phone.to_owner()[1].startswith("Answer to Anything urgent?")
        self._nothing_more_comes(phone, 2)

    def test_an_answer_telegram_refuses_is_said_to_be_in_qbots_own_chat(
        self, phone: Phone, models: TalkingModels
    ) -> None:
        self._answered_while(phone, models, lambda: phone.telegram.refuse_sends(1))

        until(
            lambda: (
                phone.to_owner()
                == [
                    "Done in 0s",
                    "Done in 0s. Telegram didn't take the answer: it's in qbot's own chat.",
                ]
            )
        )
        self._nothing_more_comes(phone, 2)

    def test_an_answer_not_sent_before_qbot_stops_comes_when_it_starts(
        self, phone: Phone, models: TalkingModels
    ) -> None:
        self._answered_while(phone, models, lambda: phone.telegram.fail_sends(2))
        until(lambda: phone.to_owner() == ["Done in 0s"])

        phone.restart()
        phone.sweep()

        until(lambda: len(phone.to_owner()) == 2)
        assert phone.to_owner()[1].startswith("Answer to Anything urgent?")

    @staticmethod
    def _answered_while(phone: Phone, models: TalkingModels, broken: Callable[[], None]) -> None:
        gate = models.hold("Anything urgent?")
        phone.telegram.message(OWNER, "Anything urgent?")
        until(lambda: phone.to_owner() == [WORKING])
        broken()
        gate.set()

    @staticmethod
    def _nothing_more_comes(phone: Phone, count: int) -> None:
        phone.sweep()
        time.sleep(0.1)
        assert len(phone.to_owner()) == count


def test_stopping_the_app_stops_long_polling(phone: Phone) -> None:
    until(lambda: phone.telegram.polling() == 1)
    phone.close()
    phone.telegram.message(OWNER, "Are you there?")
    time.sleep(0.1)

    assert phone.telegram.polling() == 0
    assert phone.telegram.pending_updates() == 1
    phone._open = _Closed()  # pyright: ignore[reportPrivateUsage]


class _Closed:
    def __exit__(self, *_: object) -> None:
        return None


class TestSchedulesOnTelegram:
    def test_a_schedule_asked_for_here_answers_each_run_here(
        self, phone: Phone, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        phone.telegram.message(OWNER, "schedule every day at 10:00 check flight prices")
        until(lambda: len(phone.to_owner()) == 2)
        approve_waiting(phone.client)

        phone.clock.advance(timedelta(hours=1, minutes=1))
        assert phone.client.portal is not None
        phone.client.portal.call(phone.app.state.timer.tick)

        until(lambda: len(phone.to_owner()) == 4)
        assert phone.to_owner()[2] == "Running schedule #1: check flight prices"
        assert phone.to_owner()[3].startswith("Answer to check flight prices")

    def test_a_schedule_made_on_the_web_answers_here_when_telegram_is_the_only_surface(
        self, phone: Phone, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        phone.telegram.message(OWNER, "schedules")  # The Owner has written to the bot.
        until(lambda: len(phone.to_owner()) == 1)
        listed = phone.client.get("/api/schedules").json()
        assert (listed["surfaces"], listed["defaultAnswersOn"]) == (["telegram"], "telegram")
        made = phone.client.post(
            "/api/schedules",
            json={"text": "check flight prices", "rule": {"kind": "daily", "time": "10:00"}},
        )
        assert made.status_code == 201, made.text
        assert made.json()["answersWhere"] == "answers on Telegram"

        phone.clock.advance(timedelta(hours=1, minutes=1))
        assert phone.client.portal is not None
        phone.client.portal.call(phone.app.state.timer.tick)

        until(lambda: len(phone.to_owner()) == 3)
        assert phone.to_owner()[1] == "Running schedule #1: check flight prices"
        assert phone.to_owner()[2].startswith("Answer to check flight prices")

    def test_a_schedule_made_on_the_web_for_the_web_stays_off_telegram(self, phone: Phone) -> None:
        made = phone.client.post(
            "/api/schedules",
            json={
                "text": "Calendar",
                "rule": {"kind": "daily", "time": "10:00"},
                "answersOn": "web",
            },
        )
        assert made.status_code == 201, made.text
        phone.clock.advance(timedelta(days=1))
        assert phone.client.portal is not None
        phone.client.portal.call(phone.app.state.timer.tick)

        task = until(
            lambda: next(
                (t for t in phone.client.get("/api/tasks").json() if t["text"] == "Calendar"), None
            )
        )
        until(lambda: phone.client.get(f"/api/tasks/{task['id']}").json()["status"] == "done")
        phone.sweep()
        assert phone.to_owner() == []

    def test_switching_to_telegram_brings_only_the_runs_from_then_on(
        self, phone: Phone, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
        phone.telegram.message(OWNER, "schedules")  # The Owner has written to the bot.
        until(lambda: len(phone.to_owner()) == 1)
        fields = {"text": "check flight prices", "rule": {"kind": "daily", "time": "10:00"}}
        made = phone.client.post("/api/schedules", json={**fields, "answersOn": "web"})
        assert made.status_code == 201, made.text
        assert phone.client.portal is not None
        phone.clock.advance(timedelta(hours=1, minutes=1))
        phone.client.portal.call(phone.app.state.timer.tick)
        until(lambda: any(t["status"] == "done" for t in phone.client.get("/api/tasks").json()))

        phone.clock.advance(timedelta(minutes=5))
        moved = phone.client.put("/api/schedules/1", json={**fields, "answersOn": "telegram"})
        assert moved.status_code == 200, moved.text
        assert moved.json()["answersOn"] == "telegram"
        phone.sweep()
        assert len(phone.to_owner()) == 1  # The run before the switch stays on the web.

        phone.clock.advance(timedelta(days=1, minutes=-5))
        phone.client.portal.call(phone.app.state.timer.tick)
        until(lambda: len(phone.to_owner()) == 3)
        assert phone.to_owner()[1] == "Running schedule #1: check flight prices"

    @pytest.mark.parametrize("button", ["Approve", "Reject"])
    def test_one_asked_for_here_is_decided_here(self, phone: Phone, button: str) -> None:
        phone.telegram.message(OWNER, "schedule every day at 10:00 check flight prices")
        proposal = until(
            lambda: next((m for m in phone.telegram.messages(OWNER["id"]) if m.buttons), None)
        )
        assert proposal.text.startswith("Schedule: Schedule #1: check flight prices\n\nRuns: every")
        assert "It answers on Telegram." in proposal.text

        press = phone.telegram.press(OWNER, proposal.message_id, proposal.data(button))

        until(lambda: phone.telegram.answers() == [(press, f"{button}d.".replace("td.", "ted."))])
        left = phone.client.get("/api/schedules").json()["schedules"]
        assert [each["status"] for each in left] == (["active"] if button == "Approve" else [])


class TestWatchesOnTelegram:
    def test_a_watch_asked_for_here_is_approved_here_and_tells_here(
        self, phone: Phone, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
        phone.secrets.write(
            "github-notifications-token", "".join(["ghp_", "PLANTEDnotifications0123456789"])
        )
        phone.github.notifications = []
        phone.telegram.message(OWNER, "watch github mention then tell me")
        until(
            lambda: (
                phone.to_owner()[:1]
                == ["Watch #1 waits for your approval in the Inbox: GitHub mention."]
            )
        )

        phone.sweep()
        proposal = phone.last()
        assert proposal.text.startswith("Watch: Watch #1: GitHub mention\n\nLooks at GitHub")
        press = phone.telegram.press(OWNER, proposal.message_id, proposal.data("Approve"))
        until(lambda: phone.telegram.answers() == [(press, "Approved.")])
        assert phone.client.get("/api/watches").json()["watches"][0]["status"] == "active"

        assert phone.client.portal is not None
        phone.client.portal.call(phone.app.state.timer.tick)
        phone.github.notifications = [
            ("8", "mention", "octo-org/widgets", 12, "issue", "Ping", "2026-12-19T09:10:00Z")
        ]
        phone.clock.advance(timedelta(minutes=30))
        phone.client.portal.call(phone.app.state.timer.tick)
        phone.sweep()  # the next tick's, as Telegram's job runs before the watches' one

        notice = "Watch 'GitHub mention': Ping from octo-org/widgets"
        until(lambda: phone.to_owner()[-1] == notice)


def test_an_album_is_one_message_with_all_its_files(phone: Phone, models: TalkingModels) -> None:
    phone.telegram.album(
        OWNER,
        [FakeFile("photo", JPEG), FakeFile("photo", JPEG)],
        "What do these show?",
    )

    until(lambda: len(phone.to_owner()) == 2)
    assert phone.to_owner()[1].startswith("Answer to What do these show?")
    assert len(phone.client.get("/api/tasks").json()) == 1


def test_a_file_over_20_mb_is_refused_with_where_to_add_it(phone: Phone) -> None:
    phone.telegram.file(OWNER, FakeFile("video", b"x", caption="Look", size=21 * 1024 * 1024))

    until(lambda: len(phone.to_owner()) == 1)
    assert phone.to_owner()[0].startswith("That file is over 20 MB")
    assert phone.client.get("/api/tasks").json() == []


# --- Charts (qbot#86) ---

CHART = {
    "title": "NVDA over the past year",
    "kind": "line",
    "unit": "$",
    "labels": ["Jan", "Jun", "Dec"],
    "series": [{"name": "NVDA", "values": [191.13, 200.09, 138.57]}],
    "source": "Yahoo Finance",
}


def test_a_chart_the_task_drew_comes_as_a_photo_after_its_answer(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    call = {"name": "show_chart", "args": CHART, "id": "chart-1"}
    phone = Phone(settings, authenticator, proposing(call), tools=discover_tools())
    try:
        phone.telegram.message(OWNER, "nvidia 1 year")

        [(chat, caption, png)] = until(phone.telegram.photos)
        answer = until(lambda: next((t for t in phone.to_owner() if "Chart:" in t), None))
        assert (chat, caption) == (OWNER["id"], "NVDA over the past year")
        assert png.startswith(b"\x89PNG")
        assert "\n\nChart: NVDA over the past year\n" in answer
        assert phone.telegram.calls().index("sendPhoto") > phone.telegram.calls().index(
            "sendMessage"
        )
    finally:
        phone.close()
