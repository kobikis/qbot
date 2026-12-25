"""qbot asks the Owner a question mid-Task (`ask_owner`, qbot#116): the Task waits with it, the
Owner's answer is the tool's result in the same Task, and Skip carries on without one."""

import base64
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel

from qbot.agent.protocol import TaskRequest
from qbot.questions.gateway_tools import ASKED_AFTER, NOT_THE_OWNERS, TOO_MANY
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.fakes import MemorySecretStore
from support.gateway import MODEL, agent_client
from support.media import PNG
from support.proposing_model import proposing as calling
from support.question_scripts import AFTER_READING, ASK, ask_call, question_model
from support.rule_scripts import rule_tools

HOTEL = f"{ASK} Which hotel? | Sea View | Old Town"
PNG_DATA = base64.b64encode(PNG).decode()


class App:
    def __init__(
        self,
        settings: Settings,
        authenticator: SoftAuthenticator,
        model: Callable[[TaskRequest], BaseChatModel],
    ) -> None:
        self.settings, self.authenticator, self.model = settings, authenticator, model
        self.secrets = MemorySecretStore()
        self.clock = FakeClock()
        self._open: Any = None
        self.client = self._start(first=True)

    def _start(self, *, first: bool) -> TestClient:
        self._open = local_client(
            self.settings,
            secret_store=self.secrets,
            clock=self.clock,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, self.model),
            gateway_tools=rule_tools(),
        )
        client: TestClient = self._open.__enter__()
        if first:
            register_owner(client, self.authenticator)
        else:
            sign_in(client, self.authenticator)
        return client

    @property
    def state(self) -> Any:
        assert isinstance(self.client.app, FastAPI)
        return self.client.app.state

    def restart(self) -> None:
        self.close()
        self.client = self._start(first=False)

    def close(self) -> None:
        self._open.__exit__(None, None, None)

    def send(self, text: str, conversation: str | None = None, **more: Any) -> Any:
        return self.client.post(
            "/api/tasks", json={"text": text, "conversation": conversation, **more}
        )

    def settled(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.client.get(f"/api/tasks/{task_id}").json()
            if view["status"] != "working":
                return view
            time.sleep(0.02)
        raise AssertionError("The Task kept working.")

    def ask(self, text: str) -> dict[str, Any]:
        asked = self.send(text)
        assert asked.status_code == 201, asked.text
        return self.settled(asked.json()["id"])

    def decide(self, question: dict[str, Any], verb: str, **body: Any) -> Any:
        return self.client.post(f"/api/inbox/{question['id']}/{verb}", json=body or None)


@pytest.fixture
def make_app(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Callable[..., App]]:
    apps: list[App] = []

    def make(model: Callable[[TaskRequest], BaseChatModel] | None = None) -> App:
        apps.append(App(settings, authenticator, model or question_model()))
        return apps[-1]

    yield make
    for app in apps:
        app.close()


@pytest.fixture
def qbot(make_app: Callable[..., App]) -> App:
    return make_app()


def test_a_question_waits_with_its_task_and_shows_in_the_inbox(qbot: App) -> None:
    task = qbot.ask(HOTEL)

    assert task["status"] == "waiting"
    assert [step["text"] for step in task["steps"]] == ["Asking you a question"]
    question = task["question"]
    assert (question["kind"], question["kindLabel"]) == ("question", "Question")
    assert (question["title"], question["detail"]) == ("Which hotel?", "")
    assert question["question"] == {
        "choices": ["Sea View", "Old Town"],
        "maxLength": 10_000,
        "answer": None,
        "choicesOnly": False,
    }
    assert qbot.client.get("/api/inbox").json()["proposals"] == [question]


def test_the_next_message_in_the_conversation_answers_it_in_the_same_task(qbot: App) -> None:
    task = qbot.ask(HOTEL)

    answered = qbot.send("  Neither: the one by the station  ", task["conversationId"])

    assert answered.status_code == 200, answered.text
    assert answered.json()["id"] == task["id"]
    done = qbot.settled(task["id"])
    assert done["status"] == "done"
    assert done["answer"] == "Approved: The Owner answered: Neither: the one by the station"
    assert done["question"] is None
    [shown] = qbot.client.get("/api/inbox").json()["proposals"]
    assert shown["status"] == "approved"
    assert shown["question"]["answer"] == "Neither: the one by the station"
    assert len(qbot.client.get("/api/tasks").json()) == 1
    # Nothing waits now: the next message is a new Task.
    assert qbot.send("thanks", task["conversationId"]).status_code == 201


def test_it_is_answered_in_the_inbox_after_a_restart_too(qbot: App) -> None:
    task = qbot.ask(HOTEL)
    qbot.restart()

    assert qbot.client.get(f"/api/tasks/{task['id']}").json()["question"] == task["question"]
    assert qbot.decide(task["question"], "approve", text="Old Town").status_code == 200

    assert qbot.settled(task["id"])["answer"] == "Approved: The Owner answered: Old Town"
    again = qbot.decide(task["question"], "approve", text="Sea View")
    assert (again.status_code, again.json()) == (
        409,
        {"detail": "That question was already answered."},
    )


def test_skipping_it_tells_the_model_to_carry_on(qbot: App) -> None:
    task = qbot.ask(HOTEL)

    assert qbot.decide(task["question"], "reject").status_code == 200

    answer = qbot.settled(task["id"])["answer"]
    assert "The Owner skipped this question. Carry on with what you have" in answer
    again = qbot.decide(task["question"], "reject")
    assert again.json() == {"detail": "That question was already skipped."}


def test_an_answer_must_have_words_that_fit(qbot: App) -> None:
    task = qbot.ask(HOTEL)

    empty = qbot.decide(task["question"], "approve")
    blank = qbot.decide(task["question"], "approve", text="  \n")
    long = qbot.send("x" * 10_001, task["conversationId"])

    assert (empty.status_code, blank.status_code, long.status_code) == (422, 422, 400)
    assert empty.json() == blank.json() == {"detail": "Write an answer, or choose Skip."}
    assert long.json()["detail"].startswith("Your answer is too long: 10,001 characters")
    assert qbot.settled(task["id"])["status"] == "waiting"


def test_commands_files_and_other_conversations_dont_answer_it(qbot: App) -> None:
    task = qbot.ask(HOTEL)

    command = qbot.send("todo pay rent", task["conversationId"])
    elsewhere = qbot.send("hello")
    picture = [{"name": "a.png", "mimeType": "image/png", "data": PNG_DATA}]
    with_file = qbot.send("this one", task["conversationId"], files=picture)

    assert "reply" in command.json()
    assert elsewhere.status_code == 201
    assert (with_file.status_code, with_file.json()["status"]) == (201, "queued")
    assert qbot.settled(task["id"])["status"] == "waiting"


def test_a_question_after_external_content_says_so_first(qbot: App) -> None:
    long = "Which of these? " + "The one by the sea, or the one by the station. " * 4
    task = qbot.ask(f"{AFTER_READING} {long}")

    # The whole question is shown, though it doesn't fit the title.
    assert task["question"]["title"].endswith("…")
    assert task["question"]["detail"] == f"{ASKED_AFTER}\n\n{long.strip()}"


def test_a_schedules_run_may_not_ask(qbot: App) -> None:
    portal = qbot.client.portal
    assert portal is not None

    async def run() -> str:
        return (await qbot.state.tasks.start(HOTEL, origin="schedule")).id

    done = qbot.settled(portal.call(run))

    assert done["status"] == "done"
    assert NOT_THE_OWNERS in done["answer"]
    assert qbot.client.get("/api/inbox").json()["proposals"] == []


def test_a_task_asks_three_questions_at_most(make_app: Callable[..., App]) -> None:
    calls = [ask_call(f"Question {n}?", call_id=f"ask-{n}") for n in range(1, 5)]
    app = make_app(calling(*calls))
    task = app.ask("Plan it")

    # Each message answers the oldest one that waits.
    for n in range(1, 4):
        assert app.client.get(f"/api/tasks/{task['id']}").json()["question"]["title"] == (
            f"Question {n}?"
        )
        assert app.send(f"answer {n}", task["conversationId"]).status_code == 200

    answer = app.settled(task["id"])["answer"]
    assert [f"The Owner answered: answer {n}" in answer for n in range(1, 4)] == [True] * 3
    assert TOO_MANY in answer


def test_a_task_resumed_after_its_answer_gets_it_again_and_no_other_task_does(qbot: App) -> None:
    task = qbot.ask(HOTEL)
    qbot.send("Old Town", task["conversationId"])
    qbot.settled(task["id"])

    gateway = qbot.state.gateway
    call = {
        "name": "ask_owner",
        "arguments": ask_call("Which hotel?", "Sea View", "Old Town")["args"],
    }
    other = {"name": "ask_owner", "arguments": {"question": "Your password?"}}
    with agent_client(gateway, gateway.open(task["id"], task["conversationId"], MODEL)) as agent:
        again = agent.post("/tools/call", json=call)
        unasked = agent.post("/tools/call", json=other)
    with agent_client(gateway, gateway.open("later", task["conversationId"], MODEL)) as agent:
        later = agent.post("/tools/call", json=call)

    assert again.status_code == 200
    assert again.json()["content"] == [{"type": "text", "text": "The Owner answered: Old Town"}]
    assert (unasked.status_code, later.status_code) == (403, 403)


@pytest.mark.parametrize(
    "arguments",
    [
        {"question": "  "},
        {"question": "x" * 1_001},
        {"question": "Which?", "choices": ["a", "b", "c", "d", "e", "f"]},
        {"question": "Which?", "choices": ["x" * 61]},
        {"question": "Which?", "answer": "yes"},
    ],
)
def test_a_malformed_question_never_reaches_the_owner(
    make_app: Callable[..., App], arguments: dict[str, Any]
) -> None:
    call = {"name": "ask_owner", "args": arguments, "id": "ask-1"}
    app = make_app(calling(call))

    task = app.ask("Plan it")

    assert "Those arguments don't fit" in task["answer"]
    assert app.client.get("/api/inbox").json()["proposals"] == []
