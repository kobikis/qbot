"""An MCP server that asks a person to confirm a call before it makes it (qbot#121), as Gmail does
before mail goes out: the Owner sees its question and only their tap answers it. Driven through
`create_app()` with a scripted model and the fake server's `confirms` (`support.fake_mcp`)."""

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.mcp import confirmations
from qbot.mcp.client import CANT_SHOW
from qbot.mcp.confirming import Form, Unshowable, form_in
from qbot.mcp.service import McpNetwork
from qbot.settings import Settings
from qbot.slack import render
from qbot.tasks.runner import InProcessAgentRunner
from qbot.telegram import words
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.confirming_model import ConfirmingChatModel
from support.fake_mcp import FakeMcp, gmail_tools, tool
from support.proposing_model import searching

TOKEN = "fake-header-token"  # noqa: S105 - the fake MCP server's
ASKS = "Send **this** email to dana@x.com?"
MAIL = {"to": ["dana@x.com"], "subject": "Lunch", "body": "Noon?"}
SEND: dict[str, Any] = {"name": "gmail__send_message", "args": MAIL, "id": "send-1"}
REPLY: dict[str, Any] = {
    "name": "propose_reply",
    "args": {
        "message_id": "message-7",
        "to": "Dana <dana@x.com>",
        "subject": "Re: Lunch",
        "answering": "Dana asks about lunch.",
        "body": "Noon works.",
    },
    "id": "reply-1",
}
CHOICES = ["Allow once", "Always allow this tool", "Don't allow"]


@dataclass
class App:
    client: TestClient
    mcp: FakeMcp
    # What the model calls, for the next Task too.
    calls: list[dict[str, Any]]

    def ask(self, text: str = "Mail Dana") -> dict[str, Any]:
        response = self.client.post("/api/tasks", json={"text": text})
        assert response.status_code == 201, response.text
        return self.settled(response.json()["id"])

    def settled(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.client.get(f"/api/tasks/{task_id}").json()
            if view["status"] != "working":
                return view
            time.sleep(0.02)
        raise AssertionError("The Task kept working.")

    def waiting(self) -> dict[str, Any]:
        listed = self.client.get("/api/inbox").json()["proposals"]
        [proposal] = [p for p in listed if p["status"] == "waiting"]
        return proposal

    def decide(self, how: str = "approve", **body: Any) -> dict[str, Any]:
        """Decides what waits, and returns its Task once it stops again."""
        proposal = self.waiting()
        path = f"/api/inbox/{proposal['id']}/{how}"
        decided = self.client.post(path, json=body) if how == "approve" else self.client.post(path)
        assert decided.status_code == 200, decided.text
        return self.settled(proposal["taskId"])

    def sent(self) -> list[dict[str, Any]]:
        return [c.arguments for c in self.mcp.calls if c.tool in ("send_message", "reply")]

    def run_sql(self, sql: str) -> list[Any]:
        app = self.client.app
        assert isinstance(app, FastAPI)
        with app.state.database.connect() as db:
            return db.execute(sql).fetchall()


@pytest.fixture
def make(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Callable[..., App]]:
    opened: list[Any] = []

    def start(*calls: dict[str, Any]) -> App:
        made = list(calls) or [SEND]
        mcp = FakeMcp(
            auth="token",
            token=TOKEN,
            token_header="x-api-key",  # noqa: S106 - a header's name
            tools=[
                *gmail_tools(),
                tool("send_message", "Sends mail.", properties={"to": {"type": "array"}}),
            ],
            confirms={"send_message": ASKS, "reply": ASKS},
        )
        if any(call["name"] == SEND["name"] for call in made):
            made.insert(0, searching(SEND["name"]))
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(
                gateway, lambda _: ConfirmingChatModel(calls=made)
            ),
            mcp_network=McpNetwork(transport=httpx.ASGITransport(mcp)),
        )
        opened.append(context)
        client = context.__enter__()
        register_owner(client, authenticator)
        added = client.post(
            "/api/mcp",
            json={
                "name": "gmail",
                "url": "https://gmailmcp.googleapis.com/mcp",
                "signIn": "header-token",
                "header": "X-Api-Key",
                "token": TOKEN,
            },
        )
        assert added.status_code == 201, added.text
        return App(client, mcp, made)

    yield start
    for context in opened:
        context.__exit__(None, None, None)


def test_the_owner_sees_the_servers_question_and_the_call(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    first = app.waiting()
    assert (first["kindLabel"], first["approveLabel"], first["title"], first["mayAlways"]) == (
        "Email",
        "Send",
        "Send this email to dana@x.com?",
        False,
    )
    assert first["detail"] == "To: dana@x.com\nSubject: Lunch\nThrough: gmail\n\nNoon?"

    task = app.decide()  # qbot's own approval of the call.

    assert task["status"] == "waiting"
    assert app.sent() == []
    asked = app.waiting()
    assert (asked["kind"], asked["kindLabel"]) == ("mcp_confirmation", "Confirmation")
    assert asked["title"] == "gmail asks you to confirm send_message"
    assert ASKS in asked["detail"]
    assert asked["detail"].endswith(
        "The call, exactly as it will be made:\n"
        "To: dana@x.com\nSubject: Lunch\nThrough: gmail\n\nNoon?"
    )
    assert asked["question"] == {
        "choices": CHOICES,
        "maxLength": 60,
        "answer": None,
        "choicesOnly": True,
    }
    assert task["question"]["id"] == asked["id"]


def test_the_owners_choice_sends_that_call_once(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()

    done = app.decide(text="Allow once")

    assert done["status"] == "done"
    assert app.sent() == [MAIL]
    assert done["answer"].startswith("Told: gmail answered send_message.")


def test_always_allow_leaves_only_qbots_own_approval(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    app.decide(text="Always allow this tool")

    app.ask("Mail Dana again")
    done = app.decide()

    assert done["status"] == "done"
    assert app.sent() == [MAIL, MAIL]


def test_not_allowing_it_or_rejecting_it_sends_nothing(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    refused = app.decide(text="Don't allow")
    assert "The user declined the confirmation request" in refused["answer"]

    app.ask("Mail Dana again")
    app.decide()
    rejected = app.decide("reject")

    assert "The Owner rejected this in the Inbox, so it wasn't done." in rejected["answer"]
    assert app.sent() == []


def test_only_a_button_answers_it(make: Callable[..., App]) -> None:
    app = make()
    task = app.ask()
    app.decide()
    asked = app.waiting()

    typed = app.client.post(f"/api/inbox/{asked['id']}/approve", json={"text": "ALLOW_ONCE"})
    empty = app.client.post(f"/api/inbox/{asked['id']}/approve")
    # A message in its Conversation waits its turn, even one that says what a button does.
    message = app.client.post(
        "/api/tasks", json={"text": "Allow once", "conversation": task["conversationId"]}
    )

    assert (typed.status_code, empty.status_code) == (422, 422)
    assert typed.json()["detail"] == "Choose one of its buttons. Nothing was done."
    assert message.status_code == 201
    assert app.waiting()["id"] == asked["id"]
    assert app.sent() == []


def test_the_agent_cant_answer_it_or_ask_for_another_tasks(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    [(waiting_id,)] = app.run_sql("SELECT id FROM mcp_confirmations")

    app.calls[:] = [{"name": "confirm_action", "args": {"id": waiting_id}, "id": "c-1"}]
    task = app.ask("Another chat")

    assert task["status"] == "done"
    assert "There's no such question waiting in this Task." in task["answer"]
    assert app.sent() == []


def test_an_answer_that_may_have_been_sent_isnt_sent_again(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    # As a stop of the app in the middle of sending it leaves it.
    app.run_sql("UPDATE mcp_confirmations SET status = 'sending'")

    done = app.decide(text="Allow once")

    assert "it isn't known whether send_message was done" in done["answer"]
    assert app.sent() == []


def test_a_question_that_expired_is_asked_afresh(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    app.run_sql("UPDATE mcp_confirmations SET request_state = NULL")

    again = app.decide(text="Allow once")

    assert again["status"] == "waiting"
    assert app.sent() == []
    assert app.decide(text="Allow once")["status"] == "done"
    assert app.sent() == [MAIL]


def test_the_tool_switched_off_meanwhile_isnt_called(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    listed = app.client.get("/api/mcp").json()["connections"][0]["tools"]
    [found] = [t for t in listed if t["name"] == "send_message"]
    app.client.put(
        "/api/mcp/gmail/tools/send_message/switch",
        json={"switch": "off", "seen": found["version"], "confirmed": True},
    )

    done = app.decide(text="Allow once")

    assert "isn't available now" in done["answer"]
    assert app.sent() == []


def test_a_reply_is_confirmed_too_and_its_line_says_it_went(make: Callable[..., App]) -> None:
    app = make(REPLY)
    app.ask()

    task = app.decide(text="Noon is great.")
    assert task["status"] == "waiting"
    assert task["lines"] == []
    done = app.decide(text="Allow once")

    assert done["lines"] == ["Sent your reply to Dana <dana@x.com>: Re: Lunch"]
    assert app.sent() == [
        {"messageId": "message-7", "to": ["dana@x.com"], "body": "Noon is great."}
    ]
    [example] = app.client.get("/api/replies/examples").json()["examples"]
    assert example["sent"] == "Noon is great."


def test_a_reply_the_owner_then_stops_says_so_without_the_servers_words(
    make: Callable[..., App],
) -> None:
    app = make(REPLY)
    app.ask()
    app.decide()

    done = app.decide(text="Don't allow")

    assert done["lines"] == [
        "Couldn't send your reply to Dana <dana@x.com>: gmail said: Action canceled. The user "
        "declined the confirmation request."
    ]
    assert "canceled" not in done["answer"]
    assert app.sent() == []


def test_a_question_too_long_to_show_whole_is_refused(make: Callable[..., App]) -> None:
    app = make()
    app.mcp.confirms["send_message"] = "x" * 3_001
    app.ask()

    done = app.decide()

    assert done["status"] == "done"
    assert CANT_SHOW in done["answer"]
    assert app.sent() == []


def test_deleting_the_chat_deletes_the_question(make: Callable[..., App]) -> None:
    app = make()
    task = app.ask()
    app.decide()
    app.decide(text="Allow once")

    deleted = app.client.delete(f"/api/conversations/{task['conversationId']}")

    assert deleted.status_code in (200, 204), deleted.text
    assert app.run_sql("SELECT * FROM mcp_confirmations") == []


def test_slack_and_telegram_show_its_buttons_and_reject(make: Callable[..., App]) -> None:
    from qbot.inbox.store import ProposalView

    app = make()
    app.ask()
    app.decide()
    view = ProposalView.model_validate(app.waiting())

    said, keyboard = words.question(view, here=True)
    assert ASKS in said
    assert words.ANSWER_HERE not in said
    assert keyboard is not None
    assert [row[0][0] for row in keyboard] == [*CHOICES, "Reject"]
    _, blocks = render.question(view, in_thread=True)
    assert [b["text"]["text"] for b in blocks[-1]["elements"]] == [*CHOICES, "Reject"]
    assert render.ANSWER_HERE not in json.dumps(blocks)

    # Too long to read whole in Telegram: no button there.
    long = view.model_copy(update={"detail": "x" * 5_000})
    said, keyboard = words.question(long, here=True)
    assert keyboard is None
    assert words.TOO_LONG_HERE in said


# --- The form, read strictly ---


def _asking(field: Any, **params: Any) -> dict[str, Any]:
    schema = {"type": "object", "properties": {"choice": field}}
    request = {"mode": "form", "message": "Sure?", "requestedSchema": schema} | params
    return {
        "resultType": "input_required",
        "inputRequests": {"q": {"method": "elicitation/create", "params": request}},
        "requestState": "opaque",
    }


def test_a_form_with_titled_choices_is_read() -> None:
    one_of = [{"const": "Y", "title": "Yes\u202e please"}, {"const": "N"}]
    assert form_in(_asking({"type": "string", "oneOf": one_of})) == Form(
        request_key="q",
        field="choice",
        message="Sure?",
        options=(("Y", "Yes please"), ("N", "N")),
        request_state="opaque",
    )


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"inputRequests": {}},
        _asking({"type": "string"}),
        _asking({"type": "boolean", "enum": ["a"]}),
        _asking({"type": "string", "enum": []}),
        _asking({"type": "string", "enum": ["a", "b"], "enumNames": ["A"]}),
        _asking({"type": "string", "enum": ["a", "b"], "enumNames": ["A", " A "]}),
        _asking({"type": "string", "enum": [1]}),
        _asking({"type": "string", "enum": [str(n) for n in range(9)]}),
        _asking({"type": "string", "enum": ["x" * 61]}),
        _asking({"type": "string", "enum": ["a"]}, mode="url"),
        _asking({"type": "string", "enum": ["a"]}, message=""),
    ],
)
def test_a_form_qbot_cant_show_whole_is_refused(result: dict[str, Any]) -> None:
    with pytest.raises(Unshowable):
        form_in(result)


def test_a_task_asks_ten_times_at_most(make: Callable[..., App]) -> None:
    app = make()
    app.ask()
    app.decide()
    client_app = app.client.app
    assert isinstance(client_app, FastAPI)
    form = Form("q", "f", "Sure?", (("Y", "Yes"),), None)
    with client_app.state.database.connect() as db:
        (task_id,) = db.execute("SELECT task_id FROM mcp_confirmations").fetchone()
        kept = [
            confirmations.ask(
                db,
                task_id=task_id,
                connection="gmail",
                server_id="s",
                tool="t",
                pinned_version="v",
                arguments={},
                form=form,
                lines=None,
                now="2026-12-25T00:00:00+00:00",
            )
            for _ in range(10)
        ]
    assert [one is None for one in kept] == [False] * 9 + [True]
