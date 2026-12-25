""" "Always allow" on a Proposal in Slack (ADR-0004 amendment): a call to a connection's read may be
approved so that its tool goes On, with the Task under way held to the same rules. Driven through
`create_app()` with a fake MCP server, a fake Slack and scripted models."""

import threading
from collections.abc import Callable, Iterator
from typing import Any, override

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatResult

from qbot.agent.protocol import TaskRequest
from qbot.inbox import store
from qbot.mcp.service import McpNetwork
from qbot.settings import Settings
from qbot.slack.render import PROPOSAL_ALWAYS
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.confirming_model import ConfirmingChatModel
from support.fake_mcp import FakeMcp, tool
from support.fake_slack import Sent, click, dm
from support.proposing_model import ProposingChatModel, proposing, searching
from test_slack import SlackApp, click_value

TOKEN = "fake-header-token"  # noqa: S105 - the fake MCP server's
READ = "tasks__search_tasks"
TITLE = "MCP call: Call search_tasks on tasks"


def look(query: str) -> dict[str, Any]:
    return {"name": READ, "args": {"query": query}, "id": f"look-{query}"}


class App(SlackApp):
    mcp: FakeMcp

    def switch_of(self, name: str = "search_tasks") -> str:
        [connection] = self.client.get("/api/mcp").json()["connections"]
        [found] = [t for t in connection["tools"] if t["name"] == name]
        return found["switch"]

    def waiting(self, count: int = 1) -> list[Sent]:
        """The Proposals with buttons, once there are `count`."""

        def found() -> list[Sent] | None:
            shown = [m for m in self.slack.messages if m.buttons()]
            return shown if len(shown) == count else None

        return self.until(found, f"{count} waiting")

    def looked(self) -> list[str]:
        return [c.arguments["query"] for c in self.mcp.calls if c.tool == "search_tasks"]


type Make = Callable[..., App]


@pytest.fixture
def make(settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator) -> Iterator[Make]:
    opened: list[tuple[Any, App]] = []

    def start(model: Any) -> App:
        mcp = FakeMcp(auth="token", token=TOKEN, token_header="x-api-key")  # noqa: S106
        context = local_client(
            settings,
            clock=clock,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, model),
            mcp_network=McpNetwork(transport=httpx.ASGITransport(mcp)),
        )
        client: TestClient = context.__enter__()
        register_owner(client, authenticator)
        added = client.post(
            "/api/mcp",
            json={
                "name": "tasks",
                "url": "https://tasks.mcp.example/mcp",
                "signIn": "header-token",
                "header": "X-Api-Key",
                "token": TOKEN,
            },
        )
        assert added.status_code == 201, added.text
        app = App(client, clock)
        app.mcp = mcp
        app.claim()
        opened.append((context, app))
        return app

    yield start
    for context, app in opened:
        app.client.portal.call(app.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]
        context.__exit__(None, None, None)


def one_by_one(*calls: dict[str, Any]) -> Callable[[TaskRequest], BaseChatModel]:
    """A model that makes its calls one at a time, then answers with the last result."""

    def model(_: TaskRequest) -> BaseChatModel:
        return ConfirmingChatModel(calls=[searching(READ), *calls])

    return model


def test_a_read_goes_on_and_the_next_task_doesnt_ask(make: Make) -> None:
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.send(dm("look up rent", "5.0"))
    [proposal] = app.waiting()
    assert [b["text"]["text"] for b in proposal.buttons()] == ["Approve", "Always allow", "Reject"]
    means = proposal.button("Always allow")["confirm"]["text"]["text"]
    assert "without asking you from now on" in means

    app.press(click(proposal, "Always allow"))

    app.message("Approved: tasks answered search_tasks.")
    assert proposal.words == f"Always allowed · {TITLE}"
    assert app.switch_of() == "on"

    app.send(dm("and again", "6.0"))
    app.until(lambda: app.looked() == ["rent", "rent"], "the second look")
    assert not any(m.buttons() for m in app.slack.messages)


def test_approve_alone_leaves_it_at_ask(make: Make) -> None:
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.send(dm("look up rent", "5.0"))
    [proposal] = app.waiting()

    app.press(click(proposal, "Approve"))

    app.message("Approved: tasks answered search_tasks.")
    assert app.switch_of() == "ask"


def test_an_action_has_no_such_button_and_a_made_up_click_does_nothing(make: Make) -> None:
    add = {"name": "tasks__create_task", "args": {"title": "Pay rent"}, "id": "add-1"}
    app = make(proposing(add, before=[searching("tasks__create_task")]))
    app.send(dm("add a task", "5.0"))
    [proposal] = app.waiting()
    assert [b["text"]["text"] for b in proposal.buttons()] == ["Approve", "Reject"]

    app.press(click_value(proposal, PROPOSAL_ALWAYS, proposal.button("Approve")["value"]))

    app.message("Couldn't do that: This Proposal has no such button.")
    assert proposal.buttons() != []
    assert (app.switch_of("create_task"), app.mcp.calls) == ("ask", [])


def test_one_the_server_changed_since_isnt_allowed(make: Make) -> None:
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.send(dm("look up rent", "5.0"))
    [proposal] = app.waiting()
    app.mcp.tools = [tool("search_tasks", "Now it does something else.", read=True)]
    app.client.post("/api/mcp/tasks/check")

    app.press(click(proposal, "Always allow"))

    app.message("Couldn't do that: qbot can't always allow that tool from here")
    assert proposal.buttons() != []
    assert (app.switch_of(), app.looked()) == ("ask", [])


def test_a_second_tap_changes_nothing(make: Make) -> None:
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.send(dm("look up rent", "5.0"))
    [proposal] = app.waiting()
    again = click(proposal, "Always allow")
    app.press(click(proposal, "Reject"))

    app.press(again)

    app.message("Couldn't do that: That Proposal was already rejected.")
    assert (app.switch_of(), app.looked()) == ("ask", [])


def test_both_happen_or_neither(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rejected on the web in the moment between the tap and the write."""
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.send(dm("look up rent", "5.0"))
    [proposal] = app.waiting()

    def too_late(*_: Any, **__: Any) -> Any:
        raise store.AlreadyDecided("rejected")

    monkeypatch.setattr(store, "decide", too_late)
    app.press(click(proposal, "Always allow"))

    app.message("Couldn't do that: That Proposal was already rejected.")
    assert (app.switch_of(), app.looked()) == ("ask", [])


def test_another_task_under_way_isnt_asked_either(make: Make) -> None:
    """Both Tasks began while the tool was at Ask; the second first calls it after it went On."""
    began, held = threading.Event(), threading.Event()

    class Held(ProposingChatModel):
        @override
        def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
            began.set()
            assert held.wait(10)
            return super()._generate(*args, **kwargs)

    def model(request: TaskRequest) -> BaseChatModel:
        kind = Held if request.text == "second" else ProposingChatModel
        return kind(calls=[look(request.text)], before=[searching(READ)])

    app = make(model)
    app.send(dm("second", "6.0"))
    assert began.wait(10)
    app.send(dm("first", "5.0"))
    [proposal] = app.waiting()
    app.press(click(proposal, "Always allow"))
    app.until(lambda: app.looked() == ["first"], "the first look")
    held.set()

    app.until(lambda: app.looked() == ["first", "second"], "the second look")
    assert not any(m.buttons() for m in app.slack.messages)


def test_a_proposal_slack_wont_take_is_said_to_be_in_the_inbox(make: Make) -> None:
    app = make(proposing(look("rent"), before=[searching(READ)]))
    app.slack.refuse_words = "Waiting for your approval: "
    app.send(dm("look up rent", "5.0"))
    said = app.message("Waiting for your approval in qbot's Inbox: Slack didn't take its message")
    assert said.thread_ts == "5.0"


def test_a_call_rejected_beside_it_still_doesnt_run(make: Make) -> None:
    """Three calls to one tool, paused together: the tool goes On while two still wait."""
    app = make(proposing(look("a"), look("b"), look("c"), before=[searching(READ)]))
    app.send(dm("look up three things", "5.0"))
    first, second, third = app.waiting(3)

    app.press(click(first, "Always allow"))
    app.press(click(second, "Reject"))
    app.press(click(third, "Approve"))

    answer = app.until(
        lambda: next((m for m in app.slack.messages if "Rejected: " in m.words), None), "the answer"
    )
    assert answer.words.count("Approved: ") == 2
    assert sorted(app.looked()) == ["a", "c"]


def test_the_same_tasks_next_call_goes_through_unasked(make: Make) -> None:
    app = make(one_by_one(look("a"), look("b"), look("c")))
    public = app.client.put("/api/mcp/tasks/public-answers", json={"public": True})
    assert public.status_code == 200, public.text
    app.send(dm("look up three things", "5.0"))
    [proposal] = app.waiting()

    app.press(click(proposal, "Always allow"))

    app.message("Told: tasks answered search_tasks.")
    assert app.looked() == ["a", "b", "c"]
    # What the app let through is in no Inbox: the Owner decided one thing.
    listed = app.client.get("/api/inbox").json()["proposals"]
    assert [(p["status"], p["always"]) for p in listed] == [("approved", True)]


def test_after_a_private_read_only_the_call_the_owner_saw_runs(make: Make) -> None:
    """Notes were read, so tools that send words out close, On ones too. The call the Owner saw
    whole and approved runs; the next one, which nobody would see, doesn't."""
    notes = {"name": "search_notes", "args": {"query": "bank"}, "id": "notes-1"}
    app = make(one_by_one(notes, look("a"), look("b")))
    app.client.post("/api/notes", json={"title": "bank", "text": "the bank's number is 12"})
    app.send(dm("look it up", "5.0"))
    [proposal] = app.waiting()

    app.press(click(proposal, "Always allow"))

    app.message("Told: Refused: tasks__search_tasks (tasks) exists, but a safety rule closed it")
    assert app.looked() == ["a"]
