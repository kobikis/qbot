"""Replies (qbot#53): `propose_reply` drafts an answer to one Gmail thread; the Owner may edit its
body in the Inbox, then Send (Gmail's `reply`) or Save as draft (`create_draft`), called by the
app with the body the Owner left there. Driven through `create_app()` with a scripted model and a
fake Gmail (`support.fake_mcp.gmail_tools`)."""

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, override

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.db import Database
from qbot.gateway import private_reads
from qbot.gateway.tools import discover_tools
from qbot.mcp.service import McpNetwork
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fake_mcp import Call, FakeMcp, gmail_tools
from support.proposing_model import ProposingChatModel

HEADER_TOKEN = "fake-header-token"  # noqa: S105 - the fake MCP server's
GMAIL = "https://gmailmcp.googleapis.com/mcp"
DRAFT = "Thursday works. See you at noon."
TO = "Dana <dana@x.com>"


def reply_call(body: str = DRAFT, call_id: str = "reply-1", **changed: str) -> dict[str, Any]:
    args = {
        "thread_id": "thread-7",
        "to": TO,
        "subject": "Re: Lunch",
        "answering": "Dana asks whether lunch on Thursday works.",
        "body": body,
    }
    return {"name": "propose_reply", "args": args | changed, "id": call_id}


class ReadThenReply(ProposingChatModel):
    """Searches the Owner's Notes (a private read) first, then makes `calls`."""

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        asked = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        if not any(isinstance(m, ToolMessage) for m in messages[asked + 1 :]):
            search = {"name": "search_notes", "args": {"query": "lunch"}, "id": "notes-1"}
            message = AIMessage(content="", tool_calls=[search])  # pyright: ignore[reportArgumentType]
            return ChatResult(generations=[ChatGeneration(message=message)])
        if len([m for m in messages[asked + 1 :] if isinstance(m, ToolMessage)]) == 1:
            message = AIMessage(content="", tool_calls=self.calls)  # pyright: ignore[reportArgumentType]
            return ChatResult(generations=[ChatGeneration(message=message)])
        return super()._generate(messages, stop, run_manager, **kwargs)


@dataclass
class Gmail:
    client: TestClient
    mcp: FakeMcp

    def ask(self, text: str = "Answer Dana about lunch") -> dict[str, Any]:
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

    def waiting(self) -> list[dict[str, Any]]:
        return [
            p for p in self.client.get("/api/inbox").json()["proposals"] if p["status"] == "waiting"
        ]

    def switch(self, tool: str, to: str) -> None:
        listed = self.client.get("/api/mcp").json()["connections"][0]["tools"]
        [found] = [t for t in listed if t["name"] == tool]
        switched = self.client.put(
            f"/api/mcp/gmail/tools/{tool}/switch",
            json={"switch": to, "seen": found["version"], "confirmed": True},
        )
        assert switched.status_code == 200, switched.text

    def database(self) -> Database:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app.state.database

    def gmail_calls(self) -> list[Call]:
        return [c for c in self.mcp.calls if c.tool in ("reply", "create_draft")]


def connect_gmail(client: TestClient) -> None:
    added = client.post(
        "/api/mcp",
        json={
            "name": "gmail",
            "url": GMAIL,
            "signIn": "header-token",
            "header": "X-Api-Key",
            "token": HEADER_TOKEN,
        },
    )
    assert added.status_code == 201, added.text


@pytest.fixture
def gmail(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[Callable[..., Gmail]]:
    opened: list[Any] = []

    def start(
        *calls: dict[str, Any],
        connected: bool = True,
        model: Callable[[], BaseChatModel] | None = None,
    ) -> Gmail:
        mcp = FakeMcp(
            auth="token",
            token=HEADER_TOKEN,
            token_header="x-api-key",  # noqa: S106 - a header's name
            tools=gmail_tools(),
        )
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(
                gateway,
                lambda _: (
                    model()
                    if model is not None
                    else ProposingChatModel(calls=list(calls) or [reply_call()])
                ),
            ),
            mcp_network=McpNetwork(transport=httpx.ASGITransport(mcp)),
        )
        opened.append(context)
        client = context.__enter__()
        register_owner(client, authenticator)
        if connected:
            connect_gmail(client)
        return Gmail(client, mcp)

    yield start
    for context in opened:
        context.__exit__(None, None, None)


def test_a_drafted_reply_waits_with_its_thread_to_subject_and_body(
    gmail: Callable[..., Gmail],
) -> None:
    app = gmail()

    task = app.ask()

    assert task["status"] == "waiting"
    [proposal] = app.waiting()
    assert (proposal["kind"], proposal["kindLabel"]) == ("reply", "Reply")
    assert (proposal["approveLabel"], proposal["secondLabel"]) == ("Send", "Save as draft")
    assert proposal["title"] == f"Reply to {TO}: Re: Lunch"
    assert proposal["detail"] == (
        f"Thread: thread-7\nTo: {TO}\nSubject: Re: Lunch\n\n"
        "Answering:\nDana asks whether lunch on Thursday works."
    )
    assert proposal["edit"]["label"] == "Body"
    assert proposal["edit"]["agentText"] == DRAFT
    # Nothing reached Gmail while it waits.
    assert app.gmail_calls() == []


def test_send_calls_gmails_reply_with_the_edited_body_and_the_task_says_so(
    gmail: Callable[..., Gmail],
) -> None:
    app = gmail()
    task = app.ask()
    [proposal] = app.waiting()

    approved = app.client.post(
        f"/api/inbox/{proposal['id']}/approve", json={"text": "Thursday is great. Noon?"}
    )

    assert approved.status_code == 200, approved.text
    done = app.settled(task["id"])
    assert done["status"] == "done"
    assert [(c.host, c.tool, c.arguments) for c in app.gmail_calls()] == [
        (
            "gmailmcp.googleapis.com",
            "reply",
            {
                "threadId": "thread-7",
                "to": TO,
                "subject": "Re: Lunch",
                "body": "Thursday is great. Noon?",
            },
        )
    ]
    assert done["answer"] == (
        f"Approved: Sent the reply to {TO}. The Owner edited it before sending."
    )
    assert done["lines"] == [f"Sent your reply to {TO}: Re: Lunch"]


def test_send_without_edits_sends_the_draft(gmail: Callable[..., Gmail]) -> None:
    app = gmail()
    task = app.ask()
    [proposal] = app.waiting()

    app.client.post(f"/api/inbox/{proposal['id']}/approve")

    assert app.settled(task["id"])["answer"] == f"Approved: Sent the reply to {TO}."
    [call] = app.gmail_calls()
    assert (call.tool, call.arguments["body"]) == ("reply", DRAFT)


def test_save_as_draft_calls_create_draft_with_the_edited_body(
    gmail: Callable[..., Gmail],
) -> None:
    app = gmail()
    task = app.ask()
    [proposal] = app.waiting()

    app.client.post(
        f"/api/inbox/{proposal['id']}/approve",
        json={"choice": "second", "text": "Maybe Thursday."},
    )

    done = app.settled(task["id"])
    [call] = app.gmail_calls()
    assert (call.tool, call.arguments["body"]) == ("create_draft", "Maybe Thursday.")
    assert done["answer"] == (
        f"Approved: Saved the reply to {TO} as a draft in Gmail; it isn't sent."
    )
    assert done["lines"] == [f"Saved your reply to {TO} as a draft in Gmail: Re: Lunch"]


def test_it_works_with_gmails_tools_switched_on(gmail: Callable[..., Gmail]) -> None:
    app = gmail()
    app.switch("reply", "on")
    app.switch("create_draft", "on")
    task = app.ask()
    [proposal] = app.waiting()

    app.client.post(f"/api/inbox/{proposal['id']}/approve", json={"text": "Yes!"})

    assert app.settled(task["id"])["status"] == "done"
    [call] = app.gmail_calls()
    assert (call.tool, call.arguments["body"]) == ("reply", "Yes!")


@pytest.mark.parametrize("tool", ["reply", "create_draft"])
def test_one_switched_off_is_refused_in_words_and_nothing_waits(
    gmail: Callable[..., Gmail], tool: str
) -> None:
    app = gmail()
    app.switch(tool, "off")

    task = app.ask()

    assert task["status"] == "done"
    assert app.waiting() == []
    assert (
        "Gmail's reply and create_draft must be at Ask or On for qbot to send a Reply, and "
        f"{tool} is Off"
    ) in task["answer"]
    assert app.gmail_calls() == []


def test_gmail_not_connected_is_refused_in_words_and_nothing_waits(
    gmail: Callable[..., Gmail],
) -> None:
    app = gmail(connected=False)

    task = app.ask()

    assert task["status"] == "done"
    assert app.waiting() == []
    assert "Gmail isn't connected, so qbot can't send a Reply" in task["answer"]


def test_a_reply_is_never_closed_by_a_private_read() -> None:
    [tool] = [t for t in discover_tools().all() if t.name == "propose_reply"]

    # Not after the Owner's Notes, nor after another operator's read: the Owner sees every call.
    assert not private_reads.closes(tool, {"qbot"})
    assert not private_reads.closes(tool, {"example.com", "googleapis.com"})
    assert tool.private_read is False
    assert tool.outbound is not None
    assert tool.outbound.operator == "googleapis.com"


def test_the_task_that_made_a_private_read_still_proposes_a_reply(
    gmail: Callable[..., Gmail],
) -> None:
    app = gmail(model=lambda: ReadThenReply(calls=[reply_call()]))
    app.client.post("/api/notes", json={"title": "Lunch", "text": "Dana: Thursdays are best"})

    task = app.ask()

    assert task["status"] == "waiting"
    [proposal] = app.waiting()
    assert proposal["kind"] == "reply"
    with app.database().read() as db:
        read = db.execute(
            "SELECT 1 FROM task_private_reads WHERE task_id = ?", (task["id"],)
        ).fetchone()
    assert read is not None


def test_a_gmail_call_that_fails_is_reported_and_not_counted_as_sent(
    gmail: Callable[..., Gmail], caplog: pytest.LogCaptureFixture
) -> None:
    app = gmail()
    app.mcp.answers["reply"] = lambda _: {
        "isError": True,
        "content": [{"type": "text", "text": "Quota exceeded"}],
    }
    task = app.ask()
    [proposal] = app.waiting()

    with caplog.at_level(logging.WARNING, logger="qbot.replies"):
        app.client.post(f"/api/inbox/{proposal['id']}/approve", json={"text": "Yes!"})
        done = app.settled(task["id"])

    assert done["status"] == "done"
    assert done["lines"] == [f"Couldn't send your reply to {TO}: Gmail said: Quota exceeded"]
    assert f"The reply to {TO} was not sent: Gmail refused it." in done["answer"]
    # Gmail's own words go to the Owner, never the model.
    assert "Quota" not in done["answer"]
    assert any("Gmail's reply failed" in r.getMessage() for r in caplog.records)


def test_a_reply_tool_the_server_changed_isnt_called(gmail: Callable[..., Gmail]) -> None:
    app = gmail()
    task = app.ask()
    [proposal] = app.waiting()
    # Gmail's reply changes on the server: qbot won't call what the Owner didn't review.
    app.mcp.host_tools["gmailmcp.googleapis.com"] = [
        t | {"description": "Now it also forwards."} if t["name"] == "reply" else t
        for t in gmail_tools()
    ]

    app.client.post(f"/api/inbox/{proposal['id']}/approve")
    done = app.settled(task["id"])

    assert app.gmail_calls() == []
    [line] = done["lines"]
    assert line.startswith(f"Couldn't send your reply to {TO}: Gmail's reply isn't available now")
    assert "was not sent" in done["answer"]
